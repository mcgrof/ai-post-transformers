"""Every rendered visualization label is linked from its first letter."""

import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup

import rss


URL = "https://podcast.test/viz/contrastive.html"
TITLE = 'Contrastive Learning & "Data"'


def test_old_prefix_moves_inside_anchor_and_preserves_attributes():
    original = f'Before. Interactive Visualization: <a href="{URL}" target="_blank">Contrastive Learning &amp; "Data"</a>'
    fixed = rss._link_visualization_labels(original)
    soup = BeautifulSoup(fixed, "html.parser")
    anchor = soup.find("a")
    assert anchor.get_text() == "Interactive Visualization: " + TITLE
    assert anchor["href"] == URL
    assert anchor["target"] == "_blank"
    assert rss._link_visualization_labels(fixed) == fixed
    assert "Before." in soup.get_text()


def test_extraction_understands_old_and_new_anchors_and_plain_text():
    examples = [
        f'Interactive Visualization: <a href="{URL}">Contrastive Learning</a>',
        f'<a target="_blank" href="{URL}">Interactive Visualization: Contrastive Learning</a>',
        f'Interactive Visualization: Contrastive Learning\n{URL}',
    ]
    for text in examples:
        assert rss._extract_viz_links(text) == [("Contrastive Learning", URL)]


def test_sources_normalization_preserves_clickable_visualization():
    original = f'Summary\nSources: 1. A Paper\nhttps://arxiv.org/pdf/1234.56789\nInteractive Visualization: <a href="{URL}">Contrastive Learning</a>'
    normalized = rss._normalize_description_html(original)
    soup = BeautifulSoup(normalized, "html.parser")
    anchor = soup.find("a", href=URL)
    assert anchor is not None
    assert anchor.get_text() == "Interactive Visualization: Contrastive Learning"
    assert rss._extract_viz_links(normalized) == [("Contrastive Learning", URL)]


def test_card_visualization_link_starts_at_interactive():
    episode = dict(title="A podcast", date="Nov 26, 2026", description="Summary",
                   image_url="", thumb_url="", audio_url="", srt_url="",
                   viz_links=[("Contrastive Learning", URL)])
    card = BeautifulSoup(rss._render_card(episode), "html.parser")
    anchor = card.select_one(".card-viz")
    assert anchor.get_text() == "Interactive Visualization: Contrastive Learning"


def test_card_body_preserves_complete_links_for_wrapped_source_labels():
    episode = dict(title="A podcast", date="Nov 26, 2026", image_url="",
                   thumb_url="", audio_url="", srt_url="",
                   viz_links=[("Algorithm & Kernel", URL)],
                   description=('<div class="card-sources">Sources:<br>'
                                'Interactive Visualization: Algorithm<br>'
                                '&amp;amp; Kernel</div>'))
    card = BeautifulSoup(rss._render_card(episode), "html.parser")
    anchor = card.select_one(".card-sources a")
    assert anchor["href"] == URL
    assert anchor.get_text() == "Interactive Visualization: Algorithm & Kernel"


def test_feed_description_uses_the_complete_link():
    channel = ET.Element("channel")
    rss._add_episode(channel, {
        "id": 1, "title": "A podcast", "audio_file": "",
        "description": f'Interactive Visualization: <a href="{URL}">Contrastive Learning</a>',
    }, "https://podcast.test/episodes")
    description = channel.findtext("item/description")
    assert BeautifulSoup(description, "html.parser").find("a").get_text().startswith("Interactive")


def test_wrapped_duplicate_label_is_fully_linked_without_losing_citations():
    original = (f'<a href="{URL}">Interactive Visualization: Hal:\n\nMemory Agents</a>'
                '<div class="card-sources">Sources:<br>1. A cited paper<br>'
                'Interactive Visualization: Hal:<br>Memory Agents<br>Keep this citation</div>')
    fixed = rss._link_visualization_labels(original)
    soup = BeautifulSoup(fixed, "html.parser")
    links = soup.find_all("a", href=URL)
    assert len(links) == 2
    assert links[1].get_text() == "Interactive Visualization: Hal: Memory Agents"
    assert "A cited paper" in soup.get_text()
    assert "Keep this citation" in soup.get_text()
    assert rss._extract_viz_links(fixed) == [("Hal: Memory Agents", URL)]
    assert rss._link_visualization_labels(fixed) == fixed


def test_double_escaped_duplicate_label_matches_its_known_visualization():
    original = (f'<a href="{URL}">Interactive Visualization: Algorithm &amp; Kernel</a>'
                '<div class="card-sources">Sources:<br>'
                'Interactive Visualization: Algorithm &amp;amp; Kernel</div>')
    fixed = rss._link_visualization_labels(original)
    soup = BeautifulSoup(fixed, "html.parser")
    links = soup.find_all("a", href=URL)
    assert len(links) == 2
    assert all(a.get_text() == "Interactive Visualization: Algorithm & Kernel" for a in links)
    assert rss._link_visualization_labels(fixed) == fixed
