"""Only public, actually published primary inputs prevent new submissions."""

import json
from pathlib import Path
import sqlite3

import pytest

import db
from published_coverage import build_index, matches, source_identity


@pytest.mark.parametrize(
    "url",
    [
        "http://arxiv.org/abs/2608.13023v1",
        "https://arxiv.org/pdf/2608.13023v4.pdf",
        "https://export.arxiv.org/html/2608.13023v2",
        "https://doi.org/10.48550/arXiv.2608.13023",
    ],
)
def test_version_and_url_aliases_share_identity(url):
    assert source_identity(url) == "arxiv:2608.13023"


def test_unrelated_host_cannot_claim_an_arxiv_identity():
    assert (
        source_identity("https://evil.example/arxiv.org/abs/2608.13023")
        != "arxiv:2608.13023"
    )
    assert (
        source_identity("https://arxiv.org.evil.example/abs/2608.13023")
        != "arxiv:2608.13023"
    )


@pytest.fixture
def published(tmp_path):
    conn = db.get_connection(tmp_path / "papers.db")
    db.init_db(conn)
    for number, name, visibility, directory in [
        (1, "primary", "public", "public"),
        (2, "draft", "public", "drafts"),
        (3, "secret", "private", "private"),
        (4, "unpublished", "public", "public"),
    ]:
        conn.execute(
            "INSERT INTO podcasts(id,title,publish_date,audio_file,source_urls,visibility,created_at) VALUES (?,?,?,?,?,?,?)",
            (
                number,
                name,
                "2026-12-05",
                f"/{directory}/{name}.mp3",
                json.dumps([f"https://arxiv.org/pdf/2608.1302{number}v1"]),
                visibility,
                "2026-12-05T00:00:00Z",
            ),
        )
    conn.commit()
    conn.close()
    feed = tmp_path / "podcasts/feed.xml"
    feed.parent.mkdir()
    feed.write_text("""<rss><channel>
    <item><title>primary</title><guid>primary</guid><enclosure url="https://podcast.do-not-panic.com/episodes/primary.mp3"/><description>References: https://arxiv.org/abs/2608.99999</description></item>
    <item><title>draft</title><guid>draft</guid><enclosure url="https://podcast.do-not-panic.com/episodes/draft.mp3"/></item>
    <item><title>secret</title><guid>secret</guid><enclosure url="https://podcast.do-not-panic.com/episodes/secret.mp3"/></item>
    <item><title>Legacy source</title><guid>legacy</guid><link>https://podcast.do-not-panic.com/episodes/legacy-source/</link><enclosure url="https://podcast.do-not-panic.com/episodes/legacy.m4a"/></item>
    </channel></rss>""")
    return tmp_path


def test_only_actual_primary_public_sources_are_covered(published):
    index = build_index(published)
    assert set(index["papers"]) == {"arxiv:2608.13021"}
    result = matches(["http://arxiv.org/abs/2608.13021v3"], index)
    assert (
        result[0]["url"]
        == "https://podcast.do-not-panic.com/episodes/primary/"
    )
    assert not matches(["https://arxiv.org/abs/2608.99999"], index)


def test_legacy_sources_and_junction_records_are_retained(published):
    (published / "legacy_manifest.json").write_text(
        json.dumps(
            [
                {
                    "audio_url_r2": "https://podcast.do-not-panic.com/episodes/legacy.m4a",
                    "source_url": "https://arxiv.org/abs/1706.03762",
                }
            ]
        )
    )
    with sqlite3.connect(published / "papers.db") as conn:
        conn.execute("INSERT INTO podcast_papers VALUES (1,'2401.01234v2')")
    index = build_index(published)
    assert "arxiv:1706.03762" in index["papers"]
    assert "arxiv:2401.01234" in index["papers"]


@pytest.mark.parametrize("name,number", [("secret", 3), ("draft", 2)])
def test_title_recovery_cannot_reintroduce_private_or_draft_sources(
    published, name, number
):
    title = "A unique scholarly title with enough descriptive words"
    with sqlite3.connect(published / "papers.db") as conn:
        conn.execute("UPDATE podcasts SET title=? WHERE id=?", (title, number))
        conn.execute(
            "INSERT INTO papers(arxiv_id,title,arxiv_url,fetched_at) VALUES (?,?,?,'2026-12-05')",
            (
                f"2608.1302{number}",
                title,
                f"https://arxiv.org/abs/2608.1302{number}",
            ),
        )
    feed = published / "podcasts/feed.xml"
    feed.write_text(
        feed.read_text().replace(
            f"<title>{name}</title>", f"<title>{title}</title>"
        )
    )
    assert f"arxiv:2608.1302{number}" not in build_index(published)["papers"]
