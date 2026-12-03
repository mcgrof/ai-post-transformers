"""Citation repairs require actual metadata and preserve the cited work."""

import json
from urllib.parse import quote_plus

from bs4 import BeautifulSoup
import pytest
import requests

import paper_links as links


@pytest.fixture
def cache(tmp_path):
    return links.PaperLinkCache(tmp_path / "links.db")


def paper(title="Attention Is All You Need", **changes):
    record = dict(identity="arxiv:1706.03762", title=title,
                  url="https://arxiv.org/pdf/1706.03762", provider="arxiv",
                  authors=["Ashish Vaswani"], year="2017")
    return dict(record, **changes)


def scholar(title):
    return "https://scholar.google.com/scholar?q=" + quote_plus(title)


@pytest.mark.parametrize("url, expected", [
    ("http://arxiv.org/abs/1706.03762", "https://arxiv.org/pdf/1706.03762"),
    ("https://export.arxiv.org/pdf/1706.03762v2.pdf", "https://arxiv.org/pdf/1706.03762v2"),
    ("https://arxiv.org/html/1706.03762v2", "https://arxiv.org/pdf/1706.03762v2"),
    ("https://arxiv.org/abs/cs/9901001", "https://arxiv.org/pdf/cs/9901001"),
    ("https://example.org/abs/1706.03762", None),
    ("https://arxiv.org/abs/made-up-id", None),
])
def test_pdf_url_preserves_real_identifiers_and_versions(url, expected):
    assert links.canonical_arxiv_pdf(url) == expected


def test_exact_match_ignores_punctuation_but_never_guesses_a_paper(cache):
    cache.add_records([paper()])
    assert cache.match("Attention is all you need!")["url"].endswith("1706.03762")
    assert cache.match("Attention Is Everything You Need") is None
    assert cache.match("A nonexistent paper", "Vaswani, 2017") is None


def test_title_normalization_keeps_meaningful_unicode_letters_distinct(cache):
    cache.add_records([paper("An α Model for Sequence Learning")])
    assert cache.match("An α Model for Sequence Learning")
    assert cache.match("An β Model for Sequence Learning") is None


def test_aliases_require_authors_and_combined_citations_are_not_split(cache):
    cache.add_records([paper()])
    title = "Attention Is All You Need (Transformer)"
    assert cache.match(title) is None
    assert cache.match(title, "Vaswani et al., 2017")["match_kind"] == "alias"
    assert cache.match("Attention Is All You Need / A Different Paper", "Vaswani, 2017") is None
    assert cache.match("Attention Is All You Need; A Different Paper", "Vaswani, 2017") is None
    cache.save_resolution(title, cache.match(title, "Vaswani, 2017"))
    assert cache.resolved_url(title) is None


def test_expanded_abbreviation_matches_the_published_title_with_authors(cache):
    cache.add_records([paper(
        "DistServe: Disaggregating Prefill and Decoding for Goodput-optimized Large Language Model Serving",
        authors=["Yinmin Zhong"], year="2024")])
    abbreviated = "DistServe: Disaggregating Prefill and Decoding for Goodput-Optimized LLM Serving"
    assert cache.match(abbreviated) is None
    assert cache.match(abbreviated, "Zhong et al., 2024")["match_kind"] == "alias"


def test_ambiguous_generic_title_needs_this_citations_authors_and_year(cache):
    cache.add_records([
        paper("Deep Learning", identity="doi:book", url="https://doi.org/book",
              provider="crossref", authors=["Ian Goodfellow"], year="2016"),
        paper("Deep Learning", identity="doi:article", url="https://doi.org/article",
              provider="crossref", authors=["Yann LeCun"], year="2015"),
    ])
    assert cache.match("Deep Learning") is None
    assert cache.match("Deep Learning", "Goodfellow") is None
    assert cache.match("Deep Learning", "LeCun, 2016") is None
    assert cache.match("Deep Learning", "Goodfellow, 2016")["url"].endswith("/book")
    text = (f"Sources:\n1. Deep Learning — Goodfellow, 2016\n{scholar('Deep Learning')}\n"
            f"2. Deep Learning — LeCun, 2015\n{scholar('Deep Learning')}")
    fixed, counts = links.replace_scholar_links(text, cache)
    assert "https://doi.org/book" in fixed and "https://doi.org/article" in fixed
    assert counts == {"resolved": 2, "unresolved": 0}


def test_deduplicates_index_copies_and_prefers_arxiv_pdf(cache):
    cache.add_records([
        paper(), paper(identity="openalex:W1", provider="openalex"),
        paper(identity="doi:10.1/test", provider="crossref", url="https://doi.org/10.1/test"),
    ])
    assert cache.match("Attention Is All You Need")["url"] == "https://arxiv.org/pdf/1706.03762"


def test_index_duplicates_do_not_hide_actual_paper_locations(cache):
    cache.add_records([
        paper(identity="openalex:index", provider="openalex", url="https://ci.nii.ac.jp/123"),
        paper(identity="publisher:paper", provider="openalex", url="https://proceedings.test/paper.pdf"),
    ])
    assert cache.match("Attention Is All You Need")["url"] == "https://proceedings.test/paper.pdf"


def test_repair_handles_anchors_raw_urls_and_preserves_visualization(cache):
    cache.add_records([paper()])
    url = scholar("Attention Is All You Need")
    raw = (f'Sources: 1. Attention Is All You Need — Vaswani, 2017\n{url}\n'
           'Interactive Visualization: <a href="https://example.org/viz.html">Demo</a>')
    fixed, counts = links.replace_scholar_links(raw, cache, unresolved="text")
    assert counts == {"resolved": 1, "unresolved": 0}
    assert "https://arxiv.org/pdf/1706.03762" in fixed
    assert BeautifulSoup(fixed, "html.parser").find("a")["href"].endswith("viz.html")
    anchor, counts = links.replace_scholar_links(f'<a href="{url}">{url}</a>', cache)
    tag = BeautifulSoup(anchor, "html.parser").find("a")
    assert tag["href"] == tag.get_text() == "https://arxiv.org/pdf/1706.03762"
    assert counts["resolved"] == 1


def test_unverified_citation_keeps_title_authors_and_year_without_a_fake_url(cache):
    url = scholar("Unverified Work")
    raw = f'Sources: 1. Unverified Work — An Author, 2026\n<a href="{url}">{url}</a>'
    fixed, counts = links.replace_scholar_links(raw, cache, unresolved="text")
    assert "Unverified Work — An Author, 2026" in fixed
    assert "scholar.google.com" not in fixed
    assert counts == {"resolved": 0, "unresolved": 1}
    fixed, _ = links.replace_scholar_links(f'<a href="{url}">Unverified Work</a>', cache, unresolved="text")
    assert fixed == "Unverified Work"
    kept, _ = links.replace_scholar_links(raw, cache)
    assert "scholar.google.com" in kept


def test_generation_preserves_supplied_direct_links_and_unknown_reference_text(cache):
    cache.add_records([paper()])
    sources = [dict(title="Attention Is All You Need", url=scholar("Attention Is All You Need")),
               dict(title="Primary", url="https://arxiv.org/abs/1706.03762v3"),
               dict(title="Publisher", url="https://example.org/paper.pdf"),
               dict(title="Unverified Work", authors="An Author", year="2026")]
    fixed = links.resolve_reference_urls(sources, cache=cache)
    assert [s["url"] for s in fixed] == ["https://arxiv.org/pdf/1706.03762",
        "https://arxiv.org/pdf/1706.03762v3", "https://example.org/paper.pdf", ""]
    assert fixed[-1]["title"] == "Unverified Work"
    assert "url" not in sources[-1]


def test_rss_publishing_old_drafts_uses_cached_links_without_network(cache, monkeypatch):
    import xml.etree.ElementTree as ET
    import rss

    cache.add_records([paper()])
    monkeypatch.setattr(links, "CACHE_PATH", cache.path)

    def unexpected_network(*args, **kwargs):
        raise AssertionError("RSS rendering must stay offline")

    monkeypatch.setattr(links.requests, "get", unexpected_network)
    channel = ET.Element("channel")
    rss._add_episode(channel, {
        "id": 1, "title": "An old draft", "audio_file": "",
        "description": (f"Sources: 1. Attention Is All You Need — Vaswani, 2017\n"
                        f"{scholar('Attention Is All You Need')}\n"
                        f"2. Unverified Work — An Author, 2026\n{scholar('Unverified Work')}")
    }, "https://podcast.test/episodes")
    description = channel.findtext("item/description")
    assert "https://arxiv.org/pdf/1706.03762" in description
    assert "Unverified Work — An Author, 2026" in description
    assert "scholar.google.com" not in description


def test_metadata_failure_does_not_break_generation_or_invent_links(cache, monkeypatch):
    def offline(*args, **kwargs):
        raise requests.ConnectionError("offline")
    monkeypatch.setattr(links, "fetch_arxiv_titles", offline)
    sources = [dict(title="Unverified Work", authors="An Author", year="2026")]
    assert links.resolve_reference_urls(sources, cache=cache, online=True)[0]["url"] == ""


class Response:
    status_code = 200
    headers = {}
    url = "https://metadata.test/query"
    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(response=self)
    def json(self):
        return json.loads(self.content)


def test_arxiv_metadata_produces_a_real_pdf_identifier(cache, monkeypatch):
    response = Response()
    response.content = b'''<feed xmlns="http://www.w3.org/2005/Atom">
    <entry><id>http://arxiv.org/abs/1706.03762v7</id>
    <title>Attention Is All You Need</title><published>2017-06-12</published>
    <author><name>Ashish Vaswani</name></author></entry></feed>'''
    monkeypatch.setattr(links.requests, "get", lambda *a, **k: response)
    records, total = links.fetch_arxiv_titles(["Attention Is All You Need"], cache)
    assert records[0]["url"] == "https://arxiv.org/pdf/1706.03762"
    assert total == 1
    assert cache.match("Attention Is All You Need")


def test_crossref_does_not_accept_fuzzy_search_results(cache, monkeypatch):
    response = Response()
    response.content = json.dumps({"message": {"items": [
        {"title": ["An Almost Matching Title"], "DOI": "10.1/wrong"},
        {"title": ["The Actual Paper Title"], "DOI": "10.1/right"},
    ]}}).encode()
    monkeypatch.setattr(links.requests, "get", lambda *a, **k: response)
    records = links.fetch_crossref_title("The Actual Paper Title", cache)
    assert len(records) == 1 and records[0]["url"] == "https://doi.org/10.1/right"
    assert cache.match("An Almost Matching Title") is None


def test_openalex_prefers_verified_arxiv_location(cache, monkeypatch):
    response = Response()
    response.headers = {"X-RateLimit-Remaining-USD": "0.095"}
    response.content = json.dumps({"meta": {"count": 1}, "results": [{
        "id": "https://openalex.org/W1", "title": "Attention Is All You Need",
        "doi": "https://doi.org/10.1/paper", "publication_year": 2017,
        "authorships": [{"author": {"display_name": "Ashish Vaswani"}}],
        "locations": [{"pdf_url": "https://arxiv.org/pdf/1706.03762v7.pdf"}],
    }]}).encode()
    monkeypatch.setattr(links.requests, "get", lambda *a, **k: response)
    records, total, remaining = links.fetch_openalex_titles(["Attention Is All You Need"], cache)
    assert records[0]["url"] == "https://arxiv.org/pdf/1706.03762"
    assert total == 1 and remaining == 0.095


def test_rate_limit_honors_retry_after_before_retrying(cache, monkeypatch):
    limited, success = Response(), Response()
    limited.status_code, limited.headers = 429, {"Retry-After": "180"}
    responses = iter([limited, success])
    delays = []
    monkeypatch.setattr(cache, "reserve_request", lambda *a: None)
    monkeypatch.setattr(cache, "defer_requests", lambda provider, seconds: delays.append(seconds))
    monkeypatch.setattr(links.requests, "get", lambda *a, **k: next(responses))
    assert links._metadata_get("https://example.org", {}, cache, "test", 1) is success
    assert delays == [180]


@pytest.mark.parametrize("status, headers, expected", [
    (429, {"Retry-After": "Thu, 01 Jan 1970 00:10:00 GMT"}, 600),
    (429, {}, 10),
    (503, {}, 1),
])
def test_retry_dates_and_transient_failures_use_appropriate_delays(
        cache, monkeypatch, status, headers, expected):
    failed, success = Response(), Response()
    failed.status_code, failed.headers = status, headers
    responses = iter([failed, success])
    delays = []
    monkeypatch.setattr(links.time, "time", lambda: 0)
    monkeypatch.setattr(cache, "reserve_request", lambda *a: None)
    monkeypatch.setattr(cache, "defer_requests", lambda provider, seconds: delays.append(seconds))
    monkeypatch.setattr(links.requests, "get", lambda *a, **k: next(responses))
    links._metadata_get("https://example.org", {}, cache, "crossref", 1.1)
    assert delays == [expected]


def test_metadata_requests_share_the_providers_single_concurrency_slot(cache, monkeypatch):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    second = links.PaperLinkCache(cache.path)
    active = 0
    peak = 0
    guard = threading.Lock()

    def get(*args, **kwargs):
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(active, peak)
        time.sleep(0.05)
        with guard:
            active -= 1
        response = Response()
        response.content = b'{"message":{"items":[]}}'
        return response

    monkeypatch.setattr(links.requests, "get", get)
    monkeypatch.setattr(links.PaperLinkCache, "reserve_request", lambda *a: None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda c: links.fetch_crossref_title("A Publication Title", c),
                      [cache, second]))
    assert peak == 1
