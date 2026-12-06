"""Approval requests and actual feed membership gate MCP publication."""

from scripts.publish_jobs import make_job_record
from scripts.run_paper_mcp_worker import public_feed


def test_private_python_publish_job_never_requests_mcp():
    assert make_job_record(draft_key="drafts/a.mp3")["paper_mcp_requested"]
    assert not make_job_record(draft_key="drafts/a.mp3", visibility="private")[
        "paper_mcp_requested"
    ]


def test_feed_does_not_treat_unpublished_episodes_as_public(tmp_path):
    (tmp_path / "podcasts").mkdir()
    (tmp_path / "podcasts/feed.xml").write_text(
        '<rss><channel><item><title>Public</title><link>https://podcast.do-not-panic.com/episodes/paper/</link><enclosure url="https://podcast.do-not-panic.com/episodes/paper.mp3"/></item></channel></rss>'
    )
    assert list(public_feed(tmp_path)) == ["paper.mp3"]
    path = tmp_path / "podcasts/feed.xml"
    path.write_text(
        path.read_text().replace(
            "<link>https://podcast.do-not-panic.com/episodes/paper/</link>", ""
        )
    )
    assert (
        public_feed(tmp_path)["paper.mp3"]["url"]
        == "https://podcast.do-not-panic.com/episodes/public/"
    )
