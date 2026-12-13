"""Exercise the pre-draft signal, approval lease and exact KNLP delivery."""

import json
import subprocess
import zipfile

import pytest

from aipt import factory, kv_sharing as kv
from aipt.build_queue import BuildQueue
from aipt.store import digest
from research_queue import classify_queue
from paper_record import PaperRecord

PAPER = "2609.00891"
URL = "https://arxiv.org/pdf/" + PAPER + "v2"
TITLE = "Cross-model KV cache translation"
EPISODE = dict(id=7, title="Podcast", source_urls=[URL])
APPROVAL = dict(
    job_id="job", episode_id=7, state="approved_for_publish", paper_mcp_requested=True
)


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.delenv("AIPT_KNLP_INDEX", raising=False)
    monkeypatch.delenv("AIPT_KNLP_ROOT", raising=False)


def test_queue_snapshot_precedes_and_survives_draft(tmp_path):
    records = [
        PaperRecord(arxiv_id=PAPER + "v2", title=TITLE),
        PaperRecord(
            arxiv_id="2609.09123",
            title="An adapter",
            abstract="Reuse key-value caches between different language models.",
        ),
        PaperRecord(
            arxiv_id="2609.09124", title="KV cache sharing across multiple SSDs"
        ),
        PaperRecord(arxiv_id="2609.09125", title="Cross-layer KV cache sharing"),
    ]
    kv.snapshot(dict(memory=[r.to_dict() for r in records]), tmp_path)
    candidates = json.loads((tmp_path / kv.SNAPSHOT).read_text())["candidates"]
    assert [r["arxiv_id"] for r in candidates] == [PAPER, "2609.09123"]
    assert candidates[0]["source_url"] == "https://arxiv.org/abs/" + PAPER + "v2"
    assert candidates[0]["version"] == "v2"
    assert candidates[0]["priority"] < candidates[1]["priority"]
    assert len(candidates[0]["fingerprint"]) == 64
    kv.snapshot(classify_queue([]), tmp_path)
    assert PAPER in kv.seen(tmp_path)


def test_preserve_newest_matching_arxiv_revision():
    rows = dict(
        public=[
            dict(arxiv_id=PAPER, url=URL, title=TITLE),
            dict(arxiv_id=PAPER, url=URL.replace("v2", "v1"), title=TITLE),
            dict(
                arxiv_id=PAPER, url=URL.replace(PAPER, "2601.00001") + "1", title=TITLE
            ),
        ]
    )
    assert kv.scan(rows)["candidates"][0]["version"] == "v2"


def test_unrelated_and_revised_papers():
    rows = dict(bridge=[dict(arxiv_id=PAPER + "v2", title=TITLE)])
    unrelated = {PAPER: dict(version="v2", status="unrelated")}
    assert not kv.scan(rows, unrelated)["candidates"]
    rows["bridge"][0]["arxiv_id"] = PAPER + "v3"
    assert kv.scan(rows, unrelated)["candidates"]
    assert kv.route(URL, TITLE, (), unrelated)["status"] == "unrelated"
    assert (
        kv.route(URL, TITLE, (), {PAPER: dict(version="v1", status="ready")})["status"]
        == "pending"
    )
    assert kv.route("https://example.org/paper", TITLE, (), unrelated) is None


def test_known_paper_without_keyword_and_no_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("AIPT_KNLP_ROOT", str(tmp_path))
    catalog = tmp_path / "research/kv_sharing/catalog.json"
    catalog.parent.mkdir(parents=True)
    catalog.write_text(json.dumps({"cache_bridge": {"paper_id": PAPER}}))
    queue = BuildQueue(tmp_path)
    assert not factory.intake(queue, [dict(APPROVAL, visibility="private")], [EPISODE])
    assert not queue.jobs()
    factory.intake(queue, [APPROVAL], [EPISODE])
    assert queue.jobs()[0]["state"] == "waiting_knlp"
    assert queue.claim() is None


def bind(tmp_path, monkeypatch, **changes):
    report = dict(
        schema="knlp.kv-sharing.evidence.v1",
        status="completed",
        device="cuda",
        algorithm_id="cache_bridge",
        paper_id=PAPER,
        knlp_commit="a" * 40,
        run_id="b" * 32,
        rows=[dict(metric="accuracy", n=2, native=0.5, candidate=0.5)],
    )
    report.update(changes)
    content = json.dumps(report).encode()
    sha = digest(content)
    (tmp_path / (sha + ".json")).write_bytes(content)
    index = tmp_path / "index.json"
    binding = dict(
        status="ready",
        algorithm="cache_bridge",
        knlp_commit=report["knlp_commit"],
        evidence_url="https://knlp.io/proof.json",
        evidence_sha256=sha,
    )
    index.write_text(json.dumps(dict(schema_version=1, papers={PAPER: binding})))
    monkeypatch.setenv("AIPT_KNLP_INDEX", str(index))
    return kv.route(URL, "", (), kv.index())


def test_waiting_job_resumes_once_ahead_of_ordinary_jobs(tmp_path, monkeypatch):
    queue = BuildQueue(tmp_path)
    regular = dict(EPISODE, source_urls=["https://example.org/another"])
    factory.intake(queue, [dict(APPROVAL, job_id="earlier")], [regular])
    ids = factory.intake(queue, [APPROVAL], [EPISODE], candidates={PAPER})
    assert queue.get(ids[0])["state"] == "waiting_knlp"
    binding = bind(tmp_path, monkeypatch)
    assert ids == factory.intake(queue, [APPROVAL], [EPISODE])
    claim = queue.claim()
    assert claim["id"] == ids[0] and claim["kv_sharing"] == binding
    assert "single-algorithm" in factory.conversion_prompt(claim)
    assert queue.claim()["source_url"] == "https://example.org/another"
    assert not queue.claim()


@pytest.mark.parametrize(
    "changes",
    [
        dict(device="cpu"),
        dict(status="pending"),
        dict(algorithm_id="different"),
        dict(paper_id="2301.12345"),
        dict(rows=[]),
        dict(rows=[dict(metric="a", n=2, native=1, candidate=float("nan"))]),
    ],
)
def test_no_conversion_on_mismatched_gpu_report(tmp_path, monkeypatch, changes):
    bind(tmp_path, monkeypatch, **changes)
    queue = BuildQueue(tmp_path)
    factory.intake(queue, [APPROVAL], [EPISODE])
    with pytest.raises(ValueError, match="GPU"):
        factory.build_one(
            queue, "unused", "unused", converter=lambda *_: pytest.fail("must not run")
        )
    assert queue.jobs()[0]["state"] == "failed"
    assert queue.jobs()[0]["kv_usage"]["conversion_seconds"] is None


def test_index_is_the_only_path_to_a_trusted_builder(tmp_path, monkeypatch):
    binding = bind(tmp_path, monkeypatch)
    (tmp_path / (binding["evidence_sha256"] + ".json")).write_bytes(b"changed")
    with pytest.raises(ValueError, match="digest"):
        kv.check_evidence(binding)
    for invalid in (
        dict(algorithm="../bad"),
        dict(knlp_commit="main"),
        dict(evidence_url="https://example.org/private"),
    ):
        with pytest.raises(ValueError):
            kv.route(URL, "", (), {PAPER: dict(binding, **invalid)})


def test_staged_delivery_is_reused_and_verified(tmp_path, monkeypatch):
    # Fake only the external repository and independent Paper2Agent verifier.
    # BuildQueue, git archive, stage, conversion handoff and ZIP checks run.
    repo = tmp_path / "fixture"
    for rel in ("research/kv_translate", "research/droidspeak", "LICENSES"):
        (repo / rel).mkdir(parents=True)
        (repo / rel / "marker").touch()
    for rel in ("LICENSE", "COPYING"):
        (repo / rel).touch()
    builder = repo / "research/kv_sharing/build.py"
    builder.parent.mkdir()
    builder.write_text(f"""
import hashlib, json, sys
from pathlib import Path
assert sys.argv[1:4] == ["--algorithm","cache_bridge","--out"]
out = Path(sys.argv[-1])
out.mkdir()
(out/"requirements.txt").write_bytes(b"fixture")
manifest = dict(schema={kv.CONTRACT!r},tools={sorted(kv.TOOLS)!r},algorithms=["cache_bridge"],
                paper_ids={{"cache_bridge":{PAPER!r}}},
                files={{"requirements.txt":hashlib.sha256(b"fixture").hexdigest()}})
(out/"manifest.json").write_text(json.dumps(manifest))
""")
    for args in (["init", "-q"], ["add", "."]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    revision = subprocess.check_output(
        ["git", "write-tree"], cwd=repo, text=True
    ).strip()
    builder.write_text("raise AssertionError('must use pinned source')")
    monkeypatch.setenv("AIPT_KNLP_ROOT", str(repo))
    binding = bind(tmp_path, monkeypatch, knlp_commit=revision)
    queue = BuildQueue(tmp_path)
    factory.intake(queue, [APPROVAL], [EPISODE])
    archive = tmp_path / "approved.zip"

    def convert(job, directory, root):
        event = dict(
            type="turn.completed",
            usage=dict(input_tokens=10, output_tokens=3, secret="redacted"),
        )
        (directory / "agent-events.jsonl").write_text(
            "ignored\n" + (json.dumps(event) + "\n") * 2
        )
        with zipfile.ZipFile(archive, "w") as package:
            for path in (directory / "knlp").iterdir():
                package.write(path, "paper/knlp/" + path.name)
        return dict(
            state="package_ready",
            project="project",
            reason="OK",
            reason_code="ready",
            evidence=[URL],
        )

    result = dict(
        archive=archive,
        sha256="fixture",
        tools=[dict(name=k) for k in kv.TOOLS],
        cases=[
            dict(tool="list_algorithms"),
            dict(tool="verify_algorithm", arguments={"algorithm_id": "cache_bridge"}),
        ],
    )
    monkeypatch.setattr(factory, "admit", lambda *_: result)
    job = factory.build_one(queue, "unused", "unused", converter=convert)
    assert job["state"] == "package_ready"
    assert binding["evidence_url"] in job["evidence"]
    assert job["kv_usage"]["tokens"] == {"input_tokens": 20, "output_tokens": 6}
    assert job["kv_usage"]["conversion_seconds"] >= 0
    with zipfile.ZipFile(archive) as package:
        files = {
            name.split("/")[-1]: digest(package.read(name))
            for name in package.namelist()
        }
    with pytest.raises(ValueError, match="tools"):
        kv.check_delivery(dict(result, tools=[]), binding, files)
    with zipfile.ZipFile(archive, "a") as package:
        package.writestr("other.py", "extra implementation")
    with pytest.raises(ValueError, match="Unexpected"):
        kv.check_delivery(result, binding, files)


def test_single_pass_shared_queue(tmp_path, monkeypatch):
    rows = [
        dict(arxiv_id=PAPER, arxiv_url=URL, title="DroidSpeak on GNN neighbor sampling"),
        dict(arxiv_id="2610.00120", title="GNN neighbor sampling"),
        dict(arxiv_id="2610.00121", title=TITLE, visibility="private"),
    ]
    snapshot = classify_queue(rows)
    assert len(snapshot["candidates"][0]["labels"]) == 2
    snapshot["candidates"][1]["labels"].append("kv cache sharing")
    monkeypatch.setattr(kv, "classify_paper", lambda *_: pytest.fail("reclassified"))
    kv.snapshot(snapshot, tmp_path)
    candidate, = kv.scan(snapshot)["candidates"]
    assert candidate["classifier_version"] == rows[0]["research"]["version"]
    assert candidate["version"] == "v2"
    assert candidate["signals"] == rows[0]["research"]["evidence"]["kv cache sharing"]
    assert kv.seen(tmp_path) == {PAPER}
    assert kv.scan({"private": [rows[2]]})["candidates"] == []
