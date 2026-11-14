"""Repair fallback covers without altering custom art or legacy episodes."""

from datetime import date
from pathlib import Path
from unittest.mock import Mock

from PIL import Image
import pytest

import backfill_images as backfill
from local_cover import is_title_cover, render_title_cover


def test_recognize_title_cover_without_mistaking_custom_art(tmp_path):
    fallback = tmp_path / "fallback.png"
    custom = tmp_path / "custom.png"
    render_title_cover("Paper", fallback, size=128)
    Image.new("RGB", (128, 128), "navy").save(custom)
    assert is_title_cover(fallback, "Paper")
    assert not is_title_cover(fallback, "Another paper")
    assert not is_title_cover(custom, "Paper")
    assert not is_title_cover(tmp_path / "missing.png", "Paper")


def test_recent_repair_selects_public_fallbacks_and_missing_images(
        tmp_path, monkeypatch):
    fallback = tmp_path / "fallback.png"
    custom = tmp_path / "custom.png"
    render_title_cover("Paper", fallback, size=128)
    Image.new("RGB", (128, 128), "navy").save(custom)
    base = {"title": "Paper", "description": "Published abstract",
            "audio_file": "public/2026/11/episode.mp3",
            "published_at": "2026-11-01T12:00:00+00:00",
            "image_file": str(fallback), "visibility": "public"}
    episodes = [
        dict(base, id=1),
        dict(base, id=2, image_file=str(custom)),
        dict(base, id=3, image_file=None),
        dict(base, id=4, visibility="private"),
        dict(base, id=5, audio_file="drafts/2026/11/episode.mp3"),
        dict(base, id=6, published_at="2026-09-01T00:00:00+00:00"),
    ]
    monkeypatch.setattr(backfill, "get_connection", lambda: Mock())
    monkeypatch.setattr(backfill, "init_db", lambda conn: None)
    monkeypatch.setattr(backfill, "list_podcasts", lambda conn: episodes)
    selected = backfill._find_db_episodes_needing_images(
        replace_fallbacks=True, since=date(2026, 10, 1))
    assert [ep["id"] for ep in selected] == [1, 3]


def test_replace_cached_fallback_uses_new_url_and_preserves_original(
        tmp_path, monkeypatch):
    monkeypatch.setattr(backfill, "OUTPUT_DIR", tmp_path)
    ep = {"title": "Paper", "description": "Published abstract"}
    old = tmp_path / backfill._stable_filename(ep["title"])
    render_title_cover(ep["title"], old, size=128)
    before = old.read_bytes()

    def generate(prompt, output, **kwargs):
        assert Path(output) != old
        Image.new("RGB", (128, 128), "cyan").save(output)
        return output

    monkeypatch.setattr(backfill, "generate_episode_image", generate)
    monkeypatch.setattr(backfill, "upload_file",
                        lambda c, p, k: f"https://podcast.test/{k}")
    _, url = backfill._generate_one(
        ep, {}, object(), replace_fallbacks=True)
    assert url and not url.endswith(old.name)
    assert (tmp_path / url.rsplit("/", 1)[1]).is_file()
    assert old.read_bytes() == before


def test_failed_replacement_preserves_existing_cover(tmp_path, monkeypatch):
    monkeypatch.setattr(backfill, "OUTPUT_DIR", tmp_path)
    ep = {"title": "Paper"}
    old = tmp_path / backfill._stable_filename(ep["title"])
    render_title_cover(ep["title"], old, size=128)
    before = old.read_bytes()
    monkeypatch.setattr(backfill, "generate_episode_image",
                        lambda *a, **kw: None)
    monkeypatch.setattr(backfill, "upload_file", lambda *a, **kw: pytest.fail(
        "Failed replacements must not be uploaded as successful covers"))
    assert backfill._generate_one(
        ep, {}, object(), replace_fallbacks=True) == (ep, None)
    assert old.read_bytes() == before


@pytest.mark.parametrize("scope", [
    {"episode_id": 1}, {"since": date(2026, 10, 1)},
    {"replace_fallbacks": True},
])
def test_scoped_backfill_does_not_read_or_write_legacy_feed(
        tmp_path, monkeypatch, scope):
    anchor = tmp_path / "podcasts/anchor_feed.xml"
    anchor.parent.mkdir()
    anchor.write_text("legacy feed must remain untouched")
    monkeypatch.setattr(backfill, "__file__",
                        str(tmp_path / "backfill_images.py"))
    monkeypatch.setattr(backfill, "_find_anchor_episodes_needing_images",
                        lambda *a: pytest.fail("Legacy scan outside DB scope"))
    monkeypatch.setattr(backfill, "_find_db_episodes_needing_images",
                        lambda **kw: [])
    backfill.run_backfill({}, **scope)
    assert anchor.read_text() == "legacy feed must remain untouched"
