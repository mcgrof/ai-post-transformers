import json
import sqlite3

import pytest

from aipt.store import Corpus, CorpusError, source_identity


def test_arxiv_identity_requires_the_actual_source_host():
    assert (
        source_identity("https://arxiv.org/pdf/2106.09685v2.pdf")[0]
        == "arxiv-2106.09685"
    )
    assert (
        source_identity("https://evil.example/arxiv.org/abs/2106.09685")[0]
        != "arxiv-2106.09685"
    )
    assert (
        source_identity("https://arxiv.org.evil.example/abs/2106.09685")[0]
        != "arxiv-2106.09685"
    )


@pytest.fixture
def corpus(tmp_path):
    return Corpus(tmp_path / "corpus")


def add(
    corpus,
    text,
    *,
    logical="paper",
    visibility="public",
    owner="",
    version="v1"
):
    key = corpus.upsert_paper(
        "2401.01234",
        "Pendulum calibration",
        visibility=visibility,
        owner=owner,
    )
    return corpus.put_document(
        logical,
        "source",
        "Pendulum calibration",
        "https://arxiv.org/abs/2401.01234" + version,
        [{"text": text, "locator": {"page": 7}}],
        papers=[key],
        version=version,
        visibility=visibility,
        owner=owner,
    )


def test_work_identity_preserves_version_without_title_merges():
    a, url, version = source_identity("https://arxiv.org/pdf/2401.01234v2.pdf")
    assert a == "arxiv-2401.01234" and version == "v2"
    assert url == "https://arxiv.org/abs/2401.01234v2"
    assert source_identity("2401.01234v1")[0] == a
    assert source_identity("https://example.org/other")[0] != a


def test_search_returns_exact_retained_passage_and_real_locator(corpus):
    doc = add(corpus, "Calibration uses a pendulum rather than a spring.")
    result = corpus.search('"pendulum rather than"')
    hit = result["results"][0]
    assert hit["document_id"] == doc and hit["locator"]["page"] == 7
    assert hit["version"] == "v1" and len(hit["sha256"]) == 64
    read = corpus.read(doc, section=hit["locator"]["section"])
    assert (
        read["results"][0]["text"]
        == "Calibration uses a pendulum rather than a spring."
    )
    assert corpus.search("Which papers discuss pendulum calibration?")[
        "results"
    ]


def test_repeated_sync_is_stable_and_changed_content_is_versioned(corpus):
    first = add(corpus, "Calibration agrees with the spring experiment.")
    revision = corpus.revision()
    objects = list(corpus.objects.iterdir())
    assert (
        add(corpus, "Calibration agrees with the spring experiment.") == first
    )
    assert corpus.revision() == revision
    assert list(corpus.objects.iterdir()) == objects
    second = add(corpus, "Calibration contradicts the spring experiment.")
    assert second != first
    assert corpus.read(first)["results"][0]["historical"] is True
    assert {
        r["document_id"] for r in corpus.search("calibration")["results"]
    } == {second}
    assert len(corpus.paper("2401.01234")["documents"]) == 2


def test_private_and_unknown_artifacts_do_not_affect_public_ranking_or_counts(
    corpus,
):
    add(corpus, "Public calibration of the pendulum.")
    before = corpus.search("calibration")
    add(
        corpus,
        "Secret calibration " * 200,
        logical="private-a",
        visibility="owner",
        owner="a@example.org",
    )
    add(
        corpus,
        "Secret calibration " * 400,
        logical="private-b",
        visibility="owner",
        owner="b@example.org",
    )
    add(
        corpus,
        "Unknown calibration " * 500,
        logical="unknown",
        visibility="unknown",
    )
    after = corpus.search("calibration")
    assert after["coverage"] == before["coverage"]
    assert after["corpus_revision"] == before["corpus_revision"]
    assert after["results"] == before["results"]
    public = {r["document_id"] for r in after["results"]}
    own = {
        r["document_id"]
        for r in corpus.search("calibration", owner="a@example.org")["results"]
    }
    assert len(own - public) == 1
    assert corpus.search("secret")["results"] == []


def test_private_papers_and_episode_links_do_not_leak_through_public_document(
    corpus,
):
    public = corpus.upsert_paper("2401.01234", "Public", visibility="public")
    secret = corpus.upsert_paper(
        "2401.05678", "Secret", visibility="owner", owner="a"
    )
    corpus.upsert_episode(
        "secret",
        "Secret draft",
        "https://example.org/private",
        "2026-01-01",
        [public],
        visibility="owner",
        owner="a",
    )
    corpus.put_document(
        "pub",
        "transcript",
        "Public transcript",
        "https://example.org/public",
        [{"text": "A calibration observation."}],
        papers=[public, secret],
        episodes=["secret"],
        visibility="public",
    )
    result = corpus.search("calibration")
    assert result["results"][0]["paper_keys"] == [public]
    assert result["results"][0]["episodes"] == []
    with pytest.raises(CorpusError, match="not available"):
        corpus.paper(secret)


def test_saved_results_recheck_visibility_and_authorization(corpus):
    doc = add(corpus, "Calibration retains this exact historical passage.")
    result = corpus.search("calibration")
    saved = result["result_set_id"]
    with pytest.raises(CorpusError):
        corpus.result_set(saved, owner="someone")
    add(
        corpus,
        "Calibration retains this exact historical passage.",
        visibility="owner",
        owner="a",
    )
    assert corpus.result_set(saved)["results"] == []
    with pytest.raises(CorpusError):
        corpus.read(doc)
    assert corpus.read(doc, owner="a")["results"]


def test_tombstone_removes_search_direct_reads_and_saved_results(corpus):
    doc = add(corpus, "Calibration checks the pendulum.")
    saved = corpus.search("calibration")["result_set_id"]
    corpus.retire("paper")
    assert not corpus.search("calibration")["results"]
    assert not corpus.result_set(saved)["results"]
    with pytest.raises(CorpusError):
        corpus.read(doc)


def test_missing_results_and_invalid_requests_have_explicit_states(corpus):
    assert corpus.search("quasar")["status"] == "not_found_in_harvested_corpus"
    for call in [
        lambda: corpus.read("/etc/passwd"),
        lambda: corpus.result_set("missing"),
        lambda: corpus.search("the and"),
        lambda: corpus.search("test", limit=500),
    ]:
        with pytest.raises(CorpusError):
            call()


def test_expired_result_set_is_not_silently_replaced(corpus):
    add(corpus, "Calibration checks the pendulum.")
    saved = corpus.search("calibration")["result_set_id"]
    with corpus.connection() as c:
        c.execute("UPDATE result_sets SET expires=0 WHERE id=?", (saved,))
    with pytest.raises(CorpusError) as exc:
        corpus.result_set(saved)
    assert exc.value.code == "result_set_unavailable"


def test_grep_reads_real_saved_passages_and_rejects_bad_regex(corpus):
    add(corpus, "Calibration checks a pendulum and spring.")
    saved = corpus.search("calibration")["result_set_id"]
    assert corpus.grep("pendulum and spring", saved)["results"]
    assert corpus.grep(r"pendulum.*spring", saved, regex=True)["results"]
    with pytest.raises(CorpusError) as exc:
        corpus.grep("[", saved, regex=True)
    assert exc.value.code == "invalid_pattern"


def test_interrupted_index_commit_preserves_previous_content(
    corpus, monkeypatch
):
    first = add(corpus, "Calibration agrees with the pendulum.")
    original = corpus._bump

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("Interrupted transaction")

    monkeypatch.setattr(corpus, "_bump", fail)
    with pytest.raises(sqlite3.OperationalError):
        add(corpus, "Calibration disagrees with the pendulum.")
    monkeypatch.setattr(corpus, "_bump", original)
    assert corpus.search("calibration")["results"][0]["document_id"] == first
    second = add(corpus, "Calibration disagrees with the pendulum.")
    assert corpus.search("calibration")["results"][0]["document_id"] == second


def test_long_documents_do_not_fill_all_initial_results(corpus):
    add(corpus, "Calibration tests a pendulum. " * 1000)
    add(corpus, "Calibration tests another pendulum.", logical="another")
    result = corpus.search("calibration", limit=10)
    assert len(result["results"]) == 3
    assert len({r["document_id"] for r in result["results"]}) == 2


def test_reviews_and_source_versions_keep_contradictory_provenance(corpus):
    key = corpus.upsert_paper("2401.01234", "Calibration", visibility="public")
    add(corpus, "The reported measurement was stable.")
    corpus.put_document(
        "review",
        "review",
        "Calibration review",
        "https://example.org/review",
        [
            {
                "text": "The reviewer disputed whether the measurement was stable."
            }
        ],
        papers=[key],
        visibility="public",
        rights="podcast_owned",
    )
    results = corpus.search("measurement")["results"]
    assert {r["kind"] for r in results} == {"source", "review"}
    assert all(r["source_url"] for r in results)


def test_index_rebuild_preserves_citations_and_visibility(corpus):
    add(corpus, "Calibration of the public pendulum.")
    add(
        corpus,
        "Calibration of the private pendulum.",
        logical="private",
        visibility="owner",
        owner="a",
    )
    before = corpus.search("pendulum")["results"]
    with corpus.connection() as c:
        c.execute("DROP TABLE fts_public")
        c.execute("DELETE FROM chunks")
    report = corpus.rebuild_index()
    assert report["documents"] == 2
    assert corpus.search("pendulum")["results"] == before
    assert not corpus.search("private")["results"]
    assert corpus.search("private", owner="a")["results"]
