"""Public links and package admission preserve validation boundaries."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from aipt.publication import episode_links
from aipt import publication
from aipt.releases import check_package, register_lora
from aipt.store import Corpus, CorpusError, digest


def test_site_links_stay_disabled_until_public_transport_is_activated(
    monkeypatch,
):
    monkeypatch.setattr(publication, "enabled", lambda: True)
    monkeypatch.setattr(
        publication, "settings", lambda: {"public_enabled": False}
    )
    monkeypatch.setattr(
        publication,
        "state_directory",
        lambda: pytest.fail("Must not load the catalog"),
    )
    assert publication.page_catalog() == {}


def test_only_live_paper_links_render_with_escaped_titles():
    release = dict(
        paper_key="arxiv-2401.01234",
        release_id="one",
        title="<Paper & tools>",
        capability="knowledge_only",
        status="live",
    )
    catalog = {
        "episode": [
            release,
            dict(release, release_id="two"),
            dict(release, paper_key="hidden", status="package_ready"),
        ]
    }
    result = episode_links("episode", catalog)
    assert result.count("<a href=") == 1
    assert "&lt;Paper &amp; tools&gt;" in result
    assert "hidden" not in result
    assert episode_links("unknown", catalog) == ""


def test_package_hash_is_checked_against_the_public_bytes(monkeypatch):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        def iter_content(self, size):
            yield b"wrong bytes"

    monkeypatch.setattr("requests.get", lambda *a, **kw: Response())
    with pytest.raises(ValueError, match="hash differs"):
        check_package(
            dict(
                package_url="https://example.org/server.zip",
                package_sha256=digest(b"verified bytes"),
            )
        )


def test_unverified_scientific_conversion_cannot_be_registered(tmp_path):
    project = tmp_path / "project"
    (project / "reports").mkdir(parents=True)
    for name in ("delivery-validation.json", "workflow-complete.json"):
        (project / "reports" / name).write_text(json.dumps({"success": False}))
    with pytest.raises(CorpusError, match="gates did not pass"):
        register_lora(Corpus(tmp_path / "corpus"), project)


def test_installed_command_resolves_code_from_unrelated_directory(tmp_path):
    root = Path(__file__).resolve().parent.parent
    directory = tmp_path / "commands"
    subprocess.run(
        [
            sys.executable,
            str(root / "scripts/install_aipt.py"),
            "--python",
            sys.executable,
            "--bin-dir",
            str(directory),
        ],
        check=True,
        capture_output=True,
    )
    result = subprocess.run(
        [
            str(directory / "aipt"),
            "--state-dir",
            str(tmp_path / "corpus"),
            "status",
            "--json",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(result.stdout)["status"] == "ready"
