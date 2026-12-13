# SPDX-License-Identifier: MIT
"""Exercise both refresh modes without a live arXiv or model request."""

import io
import json
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

import paper_queue
from paper_record import PaperRecord
import research_queue
from research_labels import KV, SMALL, VERSION
from research_queue import RSS_NS, classify_queue, read_queue, write_snapshot

NS = f"{{{RSS_NS}}}"


def paper(number, title="KV cache translation across models", abstract=""):
    base = f"2603.{number:05d}"
    return {
        "arxiv_id": base, "arxiv_url": f"http://arxiv.org/abs/{base}v2",
        "title": title, "abstract": abstract,
    }


def test_reclassify_preserves_manual_labels_and_removes_stale_matches():
    p = paper(1)
    p.update(labels=["other", SMALL], badges=["Bridge"])
    first = classify_queue([p])
    assert first["candidates"] == classify_queue([p])["candidates"]
    assert p["labels"] == ["other", KV]
    assert p["badges"] == ["Bridge"]
    assert p["research"]["labels"] == [KV]
    assert p["research"]["evidence"][KV]
    p["title"] = "Arithmetic in transformers"
    assert classify_queue([p])["metrics"]["matched"] == 0
    assert p["labels"] == ["other"]


def test_version_comes_from_source():
    p = paper(1)
    p.pop("arxiv_url")
    assert classify_queue([p])["candidates"][0]["arxiv_id_versioned"] == ""
    p["arxiv_url"] = paper(2)["arxiv_url"]
    with pytest.raises(ValueError, match="matching"):
        classify_queue([p])


def test_github_submission_uses_atom_revision(monkeypatch):
    raw = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
          <id>http://arxiv.org/abs/2603.00001v2</id></entry></feed>"""
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: io.BytesIO(raw))
    assert paper_queue._fetch_arxiv_meta("2603.00001")["arxiv_url"] == (
        paper(1)["arxiv_url"]
    )


@pytest.mark.parametrize("editorial", [True, False])
def test_refresh_labels_all_eligible_papers_before_selection(
    editorial, tmp_path, monkeypatch
):
    feed_dir = tmp_path / "podcasts"
    feed_dir.mkdir()
    shutil.copy(Path(paper_queue.__file__).parent / "podcasts" / "queue2.html",
                feed_dir)
    monkeypatch.setattr(paper_queue, "__file__", str(tmp_path / "paper_queue.py"))
    # The match occurs beyond the RSS description's truncation point.
    abstract = ("more " * 111) + "GNN neighbor sampling </script> & sorting"
    papers = [
        paper(1, abstract=abstract), paper(2, "MUVERA"), paper(3, "Arithmetic"),
        paper(4, "Covered"), paper(5, "Draft"), dict(paper(6), visibility="owner"),
    ]
    papers[1]["why_now"] = "unpublished editorial note"
    for name, value in {
        "get_connection": MagicMock(), "init_db": None, "get_covered_topics": [],
        "get_all_episode_arxiv_ids": {"2603.00004"},
        "_get_draft_arxiv_ids": {"2603.00005"},
        "fetch_arxiv_papers": papers, "fetch_hf_daily_papers": set(),
    }.items():
        monkeypatch.setattr(paper_queue, name, MagicMock(return_value=value))
    monkeypatch.setattr(paper_queue, "enrich_papers", lambda rows: rows)
    scorer = MagicMock()
    if editorial:
        import llm_reviewer

        def records(rows, **_):
            return [PaperRecord.from_paper_dict(p) for p in rows]

        scorer.score_papers.side_effect = records
        scorer.select_shortlist.side_effect = lambda rows: rows[:1]
        reviewer = MagicMock()
        reviewer.return_value.review_papers.side_effect = lambda rows: rows
        monkeypatch.setattr(llm_reviewer, "LLMReviewer", reviewer)
        monkeypatch.setattr(paper_queue, "_preload_editorial_scorer",
                            lambda *args: scorer)
    else:
        scorer.score_papers.side_effect = lambda rows: rows
        monkeypatch.setattr(paper_queue, "_preload_scorer", lambda *args: scorer)
    paper_queue.run_queue({
        "social_signals": {"enabled": False},
        "queue": {"top_n": 1},
        "editorial": {"enabled": editorial, "final_queue": {}},
    })
    local = tmp_path / "queue" / "research.json"
    snapshot = json.loads(local.read_text())
    assert snapshot["schema_version"] == 1
    assert local.stat().st_mode & 0o077 == 0
    rows = snapshot["candidates"]
    assert [r["labels"] for r in rows] == [[KV, SMALL], [SMALL], []]
    metrics = snapshot["metrics"]
    assert metrics["papers"] == metrics["classified"] == 3
    assert metrics["matched"] == 2
    assert metrics["counts"] == {KV: 1, SMALL: 2}
    assert metrics["cpu_ms"] >= 0 and metrics["elapsed_ms"] >= 0
    assert read_queue(local) == rows

    xml = feed_dir / "queue.xml"
    assert "unpublished editorial note" not in xml.read_text()
    channel = ET.parse(xml).find("channel")
    assert len(channel.findall("item")) == 1
    item = channel.find("item")
    assert item.findtext("guid") == "2603.00001"
    assert item.findtext("link") == papers[0]["arxiv_url"]
    assert "neighbor sampling" not in item.findtext("description")
    ext = json.loads(item.findtext(NS + "research"))
    assert ext["abstract"] == abstract
    assert ext["arxiv_id_versioned"] == "2603.00001v2"
    assert ext["labels"] == [KV, SMALL]
    assert ext["version"] == VERSION
    assert len(channel.findall(NS + "candidate")) == 1
    assert json.loads(channel.findtext(NS + "candidate"))["arxiv_id"] == "2603.00002"
    assert json.loads(channel.findtext(NS + "metrics")) == {
        **metrics, "version": VERSION,
        "omitted_candidates": 0, "omitted_abstracts": 0,
    }
    assert classify_queue(read_queue(xml))["candidates"] == rows[:2]

    html = feed_dir / "queue.html"
    assert "neighbor sampling </script>" not in html.read_text()
    assert KV in html.read_text() and SMALL in html.read_text()
    data = yaml.safe_load((tmp_path / "queue.yaml").read_text())
    if editorial:
        assert item.findtext("title") == "[Monitor] " + papers[0]["title"]
        assert item.findtext("description").endswith(
            "Status: Unreviewed\nWhy now: No editorial reason recorded."
        )
        assert read_queue(html) == read_queue(tmp_path / "queue.json")
        assert classify_queue(read_queue(html))["candidates"] == rows[:1]
        data = data["monitor"]
    assert data[0]["labels"] == [KV, SMALL]


def test_overflow_keeps_labels_before_abstracts(monkeypatch, tmp_path):
    monkeypatch.setattr(research_queue, "RSS_LIMIT", 3500)
    snapshot = classify_queue([paper(1), paper(2, abstract="x" * 4000)])
    rss = ET.fromstring("<rss><channel><item><guid>2603.00001</guid></item></channel></rss>")
    research_queue.add_research_rss(rss, snapshot)
    assert len(ET.tostring(rss)) < research_queue.RSS_LIMIT
    metrics = json.loads(rss.findtext("channel/" + NS + "metrics"))
    assert metrics["omitted_candidates"] == 0
    assert metrics["omitted_abstracts"] == 1
    assert json.loads(rss.findtext("channel/" + NS + "candidate"))["labels"] == [KV]
    assert len(snapshot["candidates"][1]["abstract"]) == 4000
    path = tmp_path / "queue.xml"
    path.write_bytes(ET.tostring(rss))
    with pytest.raises(ValueError, match="full abstracts"):
        read_queue(path)


def test_failed_write_preserves_previous_snapshot(tmp_path):
    path = tmp_path / "queue.json"
    write_snapshot({"before": True}, path)
    with pytest.raises(TypeError):
        write_snapshot({"after": object()}, path)
    assert json.loads(path.read_text()) == {"before": True}
    assert list(tmp_path.iterdir()) == [path]


def test_legacy_rss_without_full_abstract_is_not_a_backfill_source(tmp_path):
    path = tmp_path / "queue.xml"
    path.write_text("<rss><channel><item><description>...</description></item></channel></rss>")
    with pytest.raises(ValueError, match="truncates"):
        read_queue(path)
