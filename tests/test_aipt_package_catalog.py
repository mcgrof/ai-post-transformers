"""Public distribution follows actual package upload completion."""

import json
import pytest

from aipt.build_queue import BuildQueue
from aipt.package_catalog import catalog, public_approvals, publish_catalog
from aipt.publication import episode_links
from aipt.store import Corpus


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


def test_publication_requires_current_approval_and_feed_membership(queue):
    job = enqueue(queue)
    assert public_approvals(queue, queue.get(job), {}) == []
    feed = {
        "paper.mp3": dict(
            title="Paper", url="https://podcast.do-not-panic.com/episodes/paper/"
        )
    }
    assert len(public_approvals(queue, queue.get(job), feed)) == 1
    with queue.connect() as c:
        c.execute(
            "UPDATE approvals SET data=?",
            (json.dumps(dict(approval(), approved=False)),),
        )
    assert public_approvals(queue, queue.get(job), feed) == []


def test_static_catalog_shows_blockers_without_operator_state(queue, tmp_path):
    enqueue(queue)
    claim = queue.claim()
    queue.finish(
        claim["id"],
        claim["claim_token"],
        "blocked",
        reason="Missing official code",
        reason_code="source_missing",
    )
    payload, root, keys = catalog(
        queue,
        Corpus(tmp_path / "corpus"),
        {
            "paper.mp3": dict(
                title="Paper", url="https://podcast.do-not-panic.com/episodes/paper/"
            )
        },
        "/unused",
        "/unused",
    )
    assert payload["papers"][0]["state"] == "blocked"
    assert "package_url" not in payload["papers"][0]
    assert "Missing official code" in (root / "aipt/index.html").read_text()
    assert str(tmp_path) not in json.dumps(payload)


def test_package_upload_failure_does_not_promote_or_expose_links(
    queue, tmp_path, monkeypatch
):
    import zipfile
    from aipt.store import digest
    from aipt import package_catalog

    archive = tmp_path / "verified.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("paper/USAGE.md", "Install and run locally")
    job_id = enqueue(queue)
    claim = queue.claim()
    queue.finish(
        job_id,
        claim["claim_token"],
        "package_ready",
        project="unused",
        reason="Width metadata",
        package_sha256=digest(archive.read_bytes()),
    )
    monkeypatch.setattr(
        package_catalog,
        "admit",
        lambda *args: dict(
            archive=archive,
            sha256=digest(archive.read_bytes()),
            tools=["shape"],
            cases=[dict(tool="shape", arguments={}, expected_subset={"width": 2})],
            repository={"url": "https://github.com/microsoft/mup", "commit": "a" * 40},
            verified_at="2026-12-06T00:00:00Z",
        ),
    )
    corpus = Corpus(tmp_path / "corpus")
    published = {
        "paper.mp3": dict(
            title="Paper", url="https://podcast.do-not-panic.com/episodes/paper/"
        )
    }

    class Upload:
        def __init__(self, fail):
            self.fail, self.keys = fail, []

        def put_object(self, **kwargs):
            self.keys.append(kwargs["Key"])
            if self.fail:
                raise OSError("network down")

    with pytest.raises(OSError):
        publish_catalog(
            queue, corpus, published, "/unused", "/unused", Upload(True), "public"
        )
    assert queue.get(job_id)["state"] == "package_ready"
    assert not corpus.mcp_list()["releases"]
    assert not (corpus.directory / "public-catalog.json").exists()
    client = Upload(False)
    publish_catalog(queue, corpus, published, "/unused", "/unused", client, "public")
    assert client.keys[0].endswith(".zip")
    assert queue.get(job_id)["state"] == "published"
    links = json.loads((corpus.directory / "public-catalog.json").read_text())[
        "episodes"
    ]
    assert "Paper" in episode_links("paper", links)
    release = corpus.mcp_list()["releases"][0]
    assert release["transport"] == "stdio" and release["endpoint"] is None
    assert (queue.directory / "site-refresh-pending").exists()
