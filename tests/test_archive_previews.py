"""Archive previews use full artwork without loading full-size originals."""

from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from PIL import Image, features
import pytest

import r2_upload
import rss


@pytest.fixture
def episode(tmp_path):
    name = "2026-11-19-majority-vote.png"
    source = tmp_path / "public/2026/11" / name
    source.parent.mkdir(parents=True)
    Image.new("RGB", (1024, 1024), "#26bdde").save(source)
    return {
        "title": 'Majority vote & "agreement"', "slug": "majority-vote",
        "image_url": f"https://podcast.test/episodes/{name}",
        "thumb_url": "https://podcast.test/thumbs/majority-vote.webp",
        "audio_url": "https://podcast.test/episodes/majority-vote.mp3",
        "srt_url": "https://podcast.test/episodes/majority-vote.srt",
        "date": "Nov 19, 2026", "viz_links": [],
        "description": ('A full sentence about agreement. ' * 30
                        + '<div class="card-sources">Detailed citations</div>'),
    }


def derivative_paths(preview, folder, key="srcset"):
    return [(folder / urlparse(url).path.lstrip("/"), int(width[:-1]))
            for url, width in (entry.split() for entry in preview[key].split(", "))]


def test_derivatives_use_original_instead_of_128px_thumbnail(tmp_path, episode):
    output = tmp_path / "podcasts"
    tiny = output / "thumbs/majority-vote.webp"
    tiny.parent.mkdir(parents=True)
    Image.new("RGB", (128, 128), "red").save(tiny)

    preview = rss._archive_image_preview(episode, output)

    assert preview is not None
    paths = derivative_paths(preview, output)
    assert [width for path, width in paths] == [400, 800, 1024]
    for path, width in paths:
        with Image.open(path) as image:
            assert image.format == "WEBP"
            assert image.size == (width, width)
            # The full source is cyan; the obsolete thumbnail is red.
            assert image.getpixel((0, 0))[2] > image.getpixel((0, 0))[0]
    if features.check("avif"):
        for path, width in derivative_paths(preview, output, "avif_srcset"):
            with Image.open(path) as image:
                assert image.format == "AVIF"
                assert image.size == (width, width)


def test_derivative_urls_change_with_art_but_cached_files_are_reused(tmp_path, episode):
    output = tmp_path / "podcasts"
    before = rss._archive_image_preview(episode, output)
    paths = derivative_paths(before, output)
    modified = {path: path.stat().st_mtime_ns for path, _ in paths}

    assert rss._archive_image_preview(episode, output) == before
    assert {p: p.stat().st_mtime_ns for p, _ in paths} == modified

    source = tmp_path / "public/2026/11/2026-11-19-majority-vote.png"
    Image.new("RGB", (1024, 1024), "orange").save(source)
    after = rss._archive_image_preview(episode, output)
    assert after["srcset"] != before["srcset"]
    assert all(path.exists() for path, _ in paths)


def test_small_original_is_not_upscaled(tmp_path, episode):
    source = tmp_path / "public/2026/11/2026-11-19-majority-vote.png"
    Image.new("RGB", (240, 180), "cyan").save(source)

    preview = rss._archive_image_preview(episode, tmp_path / "podcasts")

    assert (preview["width"], preview["height"]) == (240, 180)
    paths = derivative_paths(preview, tmp_path / "podcasts")
    assert len(paths) == 1
    with Image.open(paths[0][0]) as image:
        assert image.size == (240, 180)


def test_missing_original_preserves_existing_thumbnail(monkeypatch, tmp_path, episode):
    import urllib.request

    episode["image_url"] = "https://podcast.test/episodes/missing.png"

    def unavailable(*args, **kwargs):
        raise URLError("offline")

    monkeypatch.setattr(urllib.request, "urlopen", unavailable)
    rss._generate_month_pages([((2026, 11), [episode])], "Podcast", tmp_path,
                              preview_months=["2026-11"])
    page = BeautifulSoup((tmp_path / "2026/11/index.html").read_text(), "html.parser")
    assert page.select_one(".card-img")["src"] == episode["thumb_url"]
    assert not page.select_one(".card-img").has_attr("srcset")


def test_missing_original_404_gets_a_readable_title_preview(monkeypatch, tmp_path, episode):
    import urllib.request

    episode["image_url"] = "https://podcast.test/episodes/missing.png"
    def unavailable(*args, **kwargs):
        raise HTTPError(episode["image_url"], 404, "missing", {}, None)
    monkeypatch.setattr(urllib.request, "urlopen", unavailable)
    preview = rss._archive_image_preview(episode, tmp_path / "podcasts")
    assert preview and preview["fallback"]
    assert preview["width"] == 1024
    assert "400w" in preview["srcset"]
    for path, width in derivative_paths(preview, tmp_path / "podcasts"):
        with Image.open(path) as image:
            image.verify()


def test_only_configured_month_uses_responsive_art_and_compact_summaries(tmp_path, episode):
    output = tmp_path / "podcasts"
    original_description = episode["description"]
    months = [((2026, 11), [episode, dict(episode, slug="second")]),
              ((2026, 10), [episode])]
    rss._generate_month_pages(months, "Podcast", output,
                              preview_months=["2026-11"])
    november = BeautifulSoup((output / "2026/11/index.html").read_text(), "html.parser")
    october = BeautifulSoup((output / "2026/10/index.html").read_text(), "html.parser")

    assert "archive-preview" in november.body["class"]
    assert not october.body.has_attr("class")
    images = [i for i in november.select("img.card-img")
              if not i.find_parent("noscript")]
    assert images[0]["loading"] == "eager"
    assert images[0]["fetchpriority"] == "high"
    assert images[1]["loading"] == "lazy"
    assert not images[1].has_attr("fetchpriority")
    for image in images:
        assert image["decoding"] == "async"
        assert image["width"] == image["height"] == "1024"
        sources = image.get("srcset", image.get("data-srcset", ""))
        assert "400w" in sources and "1024w" in sources
        assert "599px" in image["sizes"]
    assert images[1]["src"].startswith("data:image/")
    assert images[1]["data-src"].endswith(".webp")
    assert len(november.select("noscript picture img")) == 1
    assert november.select_one("noscript picture img")["srcset"] == images[1]["data-srcset"]
    assert not october.select_one(".card-img").has_attr("srcset")
    assert november.select_one(".card-artwork")["aria-label"] == (
        'Open episode: Majority vote & "agreement"')
    assert november.select_one(".card-artwork")["href"] == "../../episodes/majority-vote/"
    assert all(a["preload"] == "none" for a in november.select("audio"))
    assert len(november.select_one(".card-desc").get_text()) <= 423
    assert "Detailed citations" not in november.select_one(".card-desc").get_text()
    assert "Detailed citations" in october.select_one(".card-desc").get_text()
    assert episode["description"] == original_description
    assert november.select_one('.archive-months a[href="../../2026/10/index.html"]')


def test_missing_art_uses_placeholder(tmp_path, episode):
    episode.update(image_url="", thumb_url="")
    rss._generate_month_pages([((2026, 11), [episode])], "Podcast", tmp_path,
                              preview_months=["2026-11"])
    page = BeautifulSoup((tmp_path / "2026/11/index.html").read_text(), "html.parser")
    assert page.select_one(".card-img-placeholder")
    assert not page.select_one('img[src=""]')


def test_homepage_reuses_responsive_art_with_deferred_and_no_script_paths(
        tmp_path, monkeypatch, episode):
    from datetime import datetime, timezone

    output = tmp_path / "podcasts"
    output.mkdir()
    feed = output / "feed.xml"
    feed.write_text("<rss><channel/></rss>")
    episodes = [dict(episode, title=f"Episode {i}",
                     date_dt=datetime(2026, 11, 19, tzinfo=timezone.utc))
                for i in range(9)]
    episodes[2].update(image_url="", thumb_url="")
    monkeypatch.setattr(rss, "_extract_episodes_from_feed", lambda _: episodes)
    monkeypatch.setattr(rss, "_load_legacy_slugs", lambda: [])
    monkeypatch.setattr(rss, "_generate_thumbnail", lambda *args: None)
    for name in ("_generate_episode_pages", "_generate_month_pages", "generate_about",
                 "generate_sponsor_page", "_generate_conference_pages"):
        monkeypatch.setattr(rss, name, lambda *args, **kwargs: None)

    rss.generate_index({}, feed)

    page = BeautifulSoup((output / "index.html").read_text(), "html.parser")
    cards = page.select("#episodes > a.card")
    assert len(cards) == 8
    first = cards[0].select_one("img")
    assert first["loading"] == "eager" and first["fetchpriority"] == "high"
    assert first["decoding"] == "async"
    assert first["width"] == first["height"] == "1024"
    assert "400w" in first["srcset"] and "1024w" in first["srcset"]
    assert first["sizes"] == rss.ARCHIVE_IMAGE_SIZES
    second = cards[1].select_one("picture img")
    assert second["src"].startswith("data:image/")
    assert "400w" in second["data-srcset"]
    assert second["loading"] == "lazy" and not second.has_attr("fetchpriority")
    assert cards[1].select_one("noscript picture img")["srcset"] == second["data-srcset"]
    assert cards[2].select_one(".card-img-placeholder")
    assert not cards[2].select_one("img")
    assert all(not url.endswith(".png") for url in [first["src"], second["data-src"]])
    assert all(card["href"].startswith("episodes/") for card in cards)
    assert not page.select('img[src=""]')


def test_all_months_setting_includes_future_archives(tmp_path, episode):
    months = [((2025, 8), [episode]), ((2026, 12), [episode]),
              ((2027, 1), [episode])]
    rss._generate_month_pages(months, "Podcast", tmp_path / "podcasts",
                              preview_months=["*"])
    for (year, month), _ in months:
        page = BeautifulSoup((tmp_path / f"podcasts/{year}/{month:02d}/index.html").read_text(), "html.parser")
        assert "archive-preview" in page.body["class"]
        assert page.select_one(".card-img")["srcset"]


def test_parallel_duplicate_art_produces_complete_identical_variants(tmp_path, episode):
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=4) as pool:
        previews = list(pool.map(
            lambda _: rss._archive_image_preview(episode, tmp_path / "podcasts"),
            range(8)))
    assert all(p == previews[0] and p is not None for p in previews)
    for path, width in derivative_paths(previews[0], tmp_path / "podcasts"):
        with Image.open(path) as image:
            image.verify()
    assert not list((tmp_path / "podcasts/thumbs/archive").glob("*.tmp"))


def test_preview_upload_can_set_cache_headers_without_changing_other_assets(tmp_path):
    class Client:
        def __init__(self):
            self.args = []

        def upload_file(self, *args, **kwargs):
            self.args.append((args, kwargs))

    client = Client()
    image = tmp_path / "preview.avif"
    image.write_bytes(b"image")
    r2_upload.upload_file(client, str(image), "thumbs/archive/hash-400w.avif",
                          cache_control="public, max-age=31536000, immutable")
    r2_upload.upload_file(client, str(image), "other-image.avif")
    options = client.args[0][1]["ExtraArgs"]
    assert options["ContentType"] == "image/avif"
    assert options["CacheControl"] == "public, max-age=31536000, immutable"
    assert "CacheControl" not in client.args[1][1]["ExtraArgs"]
