"""Paper build approvals, leases and conversion failure boundaries."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import pytest

from aipt import factory
from aipt.build_queue import BuildQueue


def test_service_path_can_resolve_native_codex_from_npm_launcher(tmp_path, monkeypatch):
    launcher = tmp_path / "codex.js"
    launcher.write_text("#!/usr/bin/env node\n")
    launcher.chmod(0o755)
    binary = tmp_path / "packages/standalone/current/bin/codex"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"\x7fELFfixture")
    binary.chmod(0o755)
    monkeypatch.setattr(factory.shutil, "which", lambda _: str(launcher))
    assert factory.native_codex(tmp_path) == binary.resolve()


@pytest.fixture
def queue(tmp_path):
    return BuildQueue(tmp_path / "builds")


def approval(**kw):
    return dict(
        id="approved",
        approved=True,
        visibility="public",
        title="Paper",
        audio_basename="paper.mp3",
        **kw
    )


def enqueue(queue, **kw):
    return queue.enqueue(
        "https://arxiv.org/pdf/2203.03466v1", approval(), policy="one", **kw
    )


def test_identity_is_idempotent_but_pins_and_policy_invalidate(queue):
    first = enqueue(queue)
    assert enqueue(queue) == first
    assert enqueue(queue, fingerprint="changed bytes") != first
    assert (
        queue.enqueue("https://arxiv.org/abs/2203.03466v1", approval(), policy="one")
        == first
    )
    assert (
        queue.enqueue("https://arxiv.org/abs/2203.03466v2", approval(), policy="one")
        != first
    )
    assert (
        queue.enqueue("https://arxiv.org/abs/2203.03466v1", approval(), policy="two")
        != first
    )


def test_private_and_unapproved_are_excluded(queue):
    assert (
        queue.enqueue(
            "https://arxiv.org/abs/2203.03466",
            dict(approval(), visibility="private"),
            policy="x",
        )
        is None
    )
    with pytest.raises(ValueError, match="approval"):
        queue.enqueue(
            "https://arxiv.org/abs/2203.03466",
            dict(approval(), approved=False),
            policy="x",
        )
    assert queue.jobs() == []


def test_concurrent_claim_and_stale_token(queue):
    job_id = enqueue(queue)
    with ThreadPoolExecutor(4) as pool:
        claims = list(pool.map(lambda _: queue.claim(), range(4)))
    winner = next(c for c in claims if c)
    assert sum(c is not None for c in claims) == 1
    with queue.connect() as c:
        c.execute("UPDATE jobs SET lease=0 WHERE id=?", (job_id,))
    with pytest.raises(ValueError, match="lease"):
        queue.finish(job_id, winner["claim_token"], "skipped")
    next_claim = queue.claim()
    assert next_claim["attempts"] == 2
    with pytest.raises(ValueError, match="lease"):
        queue.finish(job_id, winner["claim_token"], "skipped")
    queue.finish(job_id, next_claim["claim_token"], "blocked", reason="GPU required")
    assert queue.claim() is None
    queue.retry(job_id)
    assert queue.claim()["attempts"] == 3


def test_repeated_crashes_require_operator_retry(queue):
    job_id = enqueue(queue)
    for _ in range(3):
        assert queue.claim()
        with queue.connect() as c:
            c.execute("UPDATE jobs SET lease=0 WHERE id=?", (job_id,))
    assert queue.claim() is None
    assert queue.get(job_id)["state"] == "failed"


def test_approval_intake_uses_primary_urls_and_basename_not_bibliography(queue):
    episode = dict(
        id=7,
        title="Paper",
        visibility="public",
        audio_file="drafts/2026/12/paper.mp3",
        source_urls='["https://arxiv.org/pdf/2203.03466v1"]',
        description="Cites https://arxiv.org/abs/9999.12345",
    )
    job = dict(
        job_id="j",
        draft_stem="drafts/2026/12/paper",
        state="approved_for_publish",
        paper_mcp_requested=True,
    )
    ids = factory.intake(queue, [job], [episode])
    assert len(ids) == 1 and len(queue.jobs()) == 1
    assert queue.jobs()[0]["paper_key"] == "arxiv-2203.03466"
    assert factory.intake(queue, [job], [episode]) == ids
    factory.intake(queue, [dict(job, visibility="private")], [episode])
    assert not queue.approvals(ids[0])[0]["approved"]
    assert factory.build_one(queue, "/unused", "/unused")["state"] == "cancelled"
    factory.intake(queue, [job], [episode])
    assert queue.get(ids[0])["state"] == "queued"


def test_long_build_rechecks_authoritative_approval_and_fails_closed(queue):
    queue.enqueue(
        "https://arxiv.org/abs/2203.03466",
        dict(approval(), origin="publish_job"),
        policy="one",
    )

    class Store:
        def load_job(self, key):
            return dict(
                paper_mcp_requested=False,
                visibility="private",
                state="approved_for_publish",
            )

    factory.refresh_approvals(queue, Store())
    assert not queue.approvals(queue.jobs()[0]["id"])[0]["approved"]

    class Offline:
        def load_job(self, key):
            raise OSError("R2 unavailable")

    with pytest.raises(OSError):
        factory.refresh_approvals(queue, Offline())


def test_legacy_jobs_do_not_backfill_entire_catalog(queue):
    factory.intake(
        queue,
        [dict(job_id="old", episode_id=7, state="publish_completed")],
        [dict(id=7, title="Old", source_urls=["https://example.org/paper.pdf"])],
    )
    assert queue.jobs() == []


@pytest.mark.parametrize("state", ["skipped", "blocked"])
def test_unavailable_method_records_real_reason_without_package(queue, state):
    enqueue(queue)

    def convert(*args):
        return dict(
            state=state,
            reason="No redistributable source",
            reason_code="license_missing",
            evidence=["https://example.org/paper"],
        )

    result = factory.build_one(queue, "/unused", "/unused", converter=convert)
    assert result["state"] == state
    assert "package_sha256" not in result


def test_failed_conversion_is_retained_and_not_automatically_retried(queue):
    job = enqueue(queue)

    def broken(*args):
        raise RuntimeError("upstream failed")

    with pytest.raises(RuntimeError):
        factory.build_one(queue, "/unused", "/unused", converter=broken)
    assert queue.get(job)["state"] == "failed"
    assert queue.claim() is None
    failure = json.loads(
        next((queue.directory / "work").rglob("failure.json")).read_text()
    )
    assert failure["message"] == "upstream failed"
    assert "upstream failed" not in queue.get(job)["reason"]


def test_unverified_package_cannot_be_promoted(queue):
    enqueue(queue)

    def unverified(job, directory, converter_root):
        return dict(
            state="package_ready",
            project="../../escape",
            reason="claimed success",
            reason_code="ready",
            evidence=["https://example.org"],
        )

    with pytest.raises(ValueError, match="escapes"):
        factory.build_one(queue, "/unused", "/unused", converter=unverified)
    assert queue.jobs()[0]["state"] == "failed"


def test_distribution_state_cannot_bypass_build_gate(queue):
    job = enqueue(queue)
    with pytest.raises(ValueError):
        queue.update_ready(job, state="published")
    claim = queue.claim()
    queue.finish(job, claim["claim_token"], "package_ready")
    with pytest.raises(ValueError):
        queue.update_ready(job, state="building")
