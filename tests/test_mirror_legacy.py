"""Verify legacy HTML titles survive feed and page rendering."""

import json
from xml.etree import ElementTree as ET

import pytest
from bs4 import BeautifulSoup

import mirror_legacy
from rss import (
    _extract_episodes_from_feed,
    _generate_episode_pages,
    _slug_from_title,
)


@pytest.mark.parametrize("heading, expected", [
    ("vLLM &amp; PagedAttention", "vLLM & PagedAttention"),
    ("vLLM &#38; PagedAttention", "vLLM & PagedAttention"),
    ("<em>vLLM</em> &amp; PagedAttention", "vLLM & PagedAttention"),
    ("Memory &lt;compute&gt; &amp; I/O", "Memory <compute> & I/O"),
    ("Strata: Hierarchical Context Caching", "Strata: Hierarchical Context Caching"),
])
def test_imported_title_round_trips_without_double_escaping(
    tmp_path, monkeypatch, heading, expected,
):
    record = mirror_legacy._parse_episode_html(f"<h1>{heading}</h1>", "paper")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([record]))
    feed = tmp_path / "anchor_feed.xml"
    monkeypatch.setattr(mirror_legacy, "MANIFEST_PATH", manifest)
    monkeypatch.setattr(mirror_legacy, "ANCHOR_FEED_PATH", feed)

    mirror_legacy.build_feed()

    assert ET.parse(feed).findtext("./channel/item/title") == expected
    episode = _extract_episodes_from_feed(feed)[0]
    episode["slug"] = _slug_from_title(episode["title"])
    page = tmp_path / "episodes" / episode["slug"] / "index.html"
    _generate_episode_pages([episode], "AI Post Transformers", tmp_path)
    rendered = BeautifulSoup(page.read_text(), "html.parser")
    assert rendered.h1.get_text() == expected
    assert episode["title"] == expected
