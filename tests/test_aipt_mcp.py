"""Exercise the installed SDK in an isolated interpreter and real transports."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from aipt.store import Corpus
from aipt.releases import build_knowledge


@pytest.fixture
def mcp_python():
    configured = os.environ.get("AIPT_MCP_PYTHON")
    if configured:
        return configured
    if importlib.util.find_spec("mcp"):
        return sys.executable
    pytest.skip("Set AIPT_MCP_PYTHON to the requirements-aipt.txt environment")


def test_cli_stdio_and_http_parity_and_paper_isolation(tmp_path, mcp_python):
    c = Corpus(tmp_path / "corpus")
    docs, releases = [], []
    for i in range(2):
        key = c.upsert_paper(
            f"2401.0123{i}", f"Calibration {i}", visibility="public"
        )
        docs.append(
            c.put_document(
                f"source-{i}",
                "source",
                f"Calibration {i}",
                f"https://arxiv.org/abs/2401.0123{i}v1",
                [
                    {
                        "text": f"Calibration of pendulum {i}.",
                        "locator": {"page": 7},
                    }
                ],
                papers=[key],
                visibility="public",
                version="v1",
            )
        )
        releases.append(build_knowledge(c, key))
    secret = c.put_document(
        "secret",
        "source",
        "Secret",
        "https://example.org/private",
        [{"text": "Private calibration contradicts the public measurement."}],
        visibility="owner",
        owner="other@example.org",
    )
    payload = {
        "state": str(c.directory),
        "documents": docs,
        "secret": secret,
        "releases": releases,
    }
    request = tmp_path / "probe.json"
    request.write_text(json.dumps(payload))
    root = Path(__file__).resolve().parent.parent
    run = subprocess.run(
        [mcp_python, str(root / "tests/aipt_mcp_probe.py"), str(request)],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(root)},
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert json.loads(run.stdout)["success"] is True


def test_release_keeps_its_source_version_after_corpus_update(tmp_path):
    c = Corpus(tmp_path / "corpus")
    key = c.upsert_paper("2401.01234", "Calibration", visibility="public")
    first = c.put_document(
        "source",
        "source",
        "Calibration",
        "https://example.org/paper",
        [{"text": "Calibration used a pendulum."}],
        papers=[key],
        visibility="public",
    )
    release = build_knowledge(c, key)
    summary = c.paper(key)["releases"][0]
    assert "paper_snapshot" not in summary
    assert "source_versions" not in summary
    assert summary["source_version_count"] == 1
    assert (
        build_knowledge(c, key)["source_versions"]
        == release["source_versions"]
    )
    c.put_document(
        "source",
        "source",
        "Calibration",
        "https://example.org/paper",
        [{"text": "Calibration used a spring."}],
        papers=[key],
        visibility="public",
    )
    allowed = [d["id"] for d in release["source_versions"]]
    result = c.search("pendulum", paper=key, documents=allowed)
    assert result["results"][0]["document_id"] == first
    assert "pendulum" in c.read(first, paper=key)["results"][0]["text"]
