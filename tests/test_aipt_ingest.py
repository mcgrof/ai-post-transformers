import json
from pathlib import Path
from unittest.mock import patch

from aipt import ingest


def test_batch_generation_has_distinct_approval_ids():
    ingest.begin_generation()
    first = ingest.generation_id()
    assert ingest.generation_id() == first
    ingest.begin_generation()
    assert ingest.generation_id() != first


from aipt.store import Corpus


def test_unselected_papers_and_generated_reviews_are_retained(tmp_path):
    c = Corpus(tmp_path / "corpus")
    ingest.record_paper(
        c,
        {
            "arxiv_id": "2401.01234",
            "title": "Unselected calibration paper",
            "abstract": "The pendulum measurement remained stable.",
            "status": "Out of scope",
            "why_not_higher": "The generated reviewer disputed the measurement.",
        },
    )
    hits = c.search("measurement")["results"]
    assert {h["kind"] for h in hits} == {"abstract", "review"}
    assert c.paper("2401.01234")["paper"]["status"] == "Out of scope"
    assert c.coverage()["papers_missing_full_text"] == 1


def test_source_bytes_survive_failed_indexing_and_pending_replay(
    tmp_path, monkeypatch
):
    directory = tmp_path / "state"
    monkeypatch.setenv("AIPT_STATE_DIR", str(directory))
    source = tmp_path / "input.md"
    source.write_text("# Calibration\nA pendulum supplies the measurement.\n")
    with patch.object(
        ingest, "retain_source", side_effect=RuntimeError("index unavailable")
    ):
        try:
            ingest.capture_source(
                "https://example.org/paper.md", source.read_text(), path=source
            )
        except RuntimeError:
            pass
    source.unlink()
    c = Corpus(directory)
    job = next((directory / "pending").glob("*.json"))
    ingest.replay_source(job, c)
    assert not job.exists()
    with c.connection() as conn:
        row = conn.execute(
            "SELECT * FROM documents WHERE kind='source'"
        ).fetchone()
        metadata = json.loads(row["metadata"])
    assert (
        (c.objects / metadata["original_object"])
        .read_text()
        .startswith("# Calibration")
    )
    assert c.search("pendulum")["results"] == []
    assert (
        c.search("pendulum", owner=ingest.settings()["owner"])["results"] == []
    )


def test_publication_does_not_publish_unlicensed_source_text(tmp_path):
    c = Corpus(tmp_path / "corpus")
    doc = ingest.retain_source(
        "https://arxiv.org/pdf/2401.01234v2",
        "A hidden source passage.",
        corpus=c,
        owner="owner",
    )
    ep = {
        "title": "Public calibration",
        "source_urls": '["https://arxiv.org/abs/2401.01234v2"]',
        "description": "A public episode discussing calibration.",
        "visibility": "public",
    }
    ingest.ingest_episode(
        c, ep, owner="owner", published=True, guid="published"
    )
    assert not c.search('"hidden source"')["results"]
    hit = c.search('"hidden source"', owner="owner")["results"][0]
    assert hit["document_id"] == doc and hit["version"] == "v2"


def test_eligible_license_and_html_headings_are_preserved(tmp_path):
    c = Corpus(tmp_path / "corpus")
    source = tmp_path / "paper.html"
    source.write_text(
        '<html><article><h1 id="method">Calibration</h1><p>A pendulum calibrates the instrument.</p></article></html>'
    )
    ingest.retain_source(
        "https://example.org/paper",
        "A pendulum calibrates the instrument.",
        corpus=c,
        path=source,
        owner="owner",
        visibility="public",
        license_url="https://creativecommons.org/licenses/by/4.0/",
    )
    hit = c.search("pendulum")["results"][0]
    assert (
        hit["locator"]["heading"] == "Calibration"
        and hit["locator"]["page"] is None
    )
    assert not ingest.redistributable(
        "https://example.org/creativecommons.org/licenses/by/4.0/"
    )


def test_private_podcasts_are_excluded_even_for_the_owner(tmp_path):
    c = Corpus(tmp_path / "corpus")
    audio = tmp_path / "private.mp3"
    audio.with_suffix(".txt").write_text("Private calibration discussion.")
    ep = {
        "title": "Private calibration",
        "audio_file": str(audio),
        "owner": "owner",
        "visibility": "private",
    }
    assert (
        ingest.ingest_episode(c, ep, owner="owner")
        == "excluded_private_podcast"
    )
    assert not c.search("calibration", owner="owner")["results"]
    assert c.coverage("owner")["papers"] == 0


def test_private_reclassification_revokes_existing_transcript_and_links(
    tmp_path,
):
    c = Corpus(tmp_path / "corpus")
    audio = tmp_path / "public.mp3"
    audio.with_suffix(".txt").write_text(
        "Calibration from a published discussion."
    )
    ep = {
        "title": "Calibration",
        "audio_file": str(audio),
        "visibility": "public",
    }
    ingest.ingest_episode(c, ep, owner="owner", published=True, guid="old")
    assert c.search("calibration")["results"]
    ingest.ingest_episode(c, dict(ep, visibility="private"), owner="owner")
    assert not c.search("calibration")["results"]
    assert not c.search("calibration", owner="owner")["results"]


def test_generation_context_uses_only_public_eligible_artifacts(
    tmp_path, monkeypatch
):
    from aipt.generation import public_evidence

    monkeypatch.setenv("AIPT_ENABLED", "1")
    monkeypatch.setenv("AIPT_STATE_DIR", str(tmp_path / "corpus"))
    c = Corpus(tmp_path / "corpus")
    for logical, kind, visibility, text in [
        ("public", "source", "public", "Calibration uses a public pendulum."),
        (
            "draft",
            "source",
            "owner",
            "Calibration includes a SECRET DRAFT claim.",
        ),
        (
            "review",
            "review",
            "public",
            "Calibration includes a GENERATED REVIEW claim.",
        ),
    ]:
        c.put_document(
            logical,
            kind,
            logical,
            "https://example.org/" + logical,
            [{"text": text}],
            visibility=visibility,
            owner="owner",
        )
    context = public_evidence("calibration", {"critical_questions": []})
    assert "public pendulum" in context
    assert "SECRET DRAFT" not in context and "GENERATED REVIEW" not in context


def test_only_the_published_generation_run_activates_its_analysis(tmp_path):
    c = Corpus(tmp_path / "corpus")
    for run in ["approved", "private"]:
        c.put_document(
            "analysis:" + run,
            "analysis",
            "Generated analysis",
            "aipt://generation/" + run,
            [{"text": "Calibration analysis for " + run}],
            visibility="unknown",
            owner="owner",
            metadata={"run_id": run},
        )
    audio = tmp_path / "public.mp3"
    audio.with_suffix(".json").write_text(
        json.dumps({"aipt_run_id": "approved"})
    )
    ingest.ingest_episode(
        c,
        {"title": "Published calibration", "audio_file": str(audio)},
        owner="owner",
        published=True,
        guid="approved",
    )
    result = c.search("calibration", owner="owner", kind="analysis")["results"]
    assert len(result) == 1 and "approved" in result[0]["excerpt"]
    assert not c.search("calibration", kind="analysis")["results"]
