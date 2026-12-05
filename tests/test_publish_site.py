"""Publication must expose listings only after their linked pages exist."""

import importlib.util
from pathlib import Path

import pytest

import r2_upload
import rss


@pytest.fixture
def publisher(monkeypatch, tmp_path):
    source = Path(__file__).resolve().parents[1] / "gen-podcast.py"
    spec = importlib.util.spec_from_file_location("gen_podcast_site", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "__file__", str(tmp_path / source.name))

    keys = [
        "feed.xml", "index.html", "queue.html", "queue.xml",
        "sponsor.html", "sister-podcasts.html",
        "thumbs/new-episode.webp", "2026/10/index.html",
        "thumbs/archive/preview-400w.webp", "thumbs/archive/preview-400w.avif",
        "episodes/new-episode/index.html", "conference/research/index.html",
    ]
    for key in keys:
        path = tmp_path / "podcasts" / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("generated content")
    for key in ["viz/new-episode.html", "images/podcast-bg.png"]:
        path = tmp_path / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("asset")

    feed_path = tmp_path / "podcasts/feed.xml"
    feed_path.write_text("<rss><channel/></rss>")
    monkeypatch.setattr(rss, "generate_feed", lambda config: str(feed_path))
    class Client:
        def put_object(self, **kwargs):
            assert kwargs['Key'] == 'published-coverage.json'
            return {}

        def get_paginator(self, operation):
            return self

        def paginate(self, **kwargs):
            return [{"Contents": []}]

    monkeypatch.setattr(r2_upload, "get_r2_client", Client)
    calls = []

    def upload(client, path, key, **kwargs):
        assert Path(path).exists()
        calls.append(key)
        upload.options[key] = kwargs
        return f"https://podcast.test/{key}"

    upload.options = {}

    def upload_feed(path):
        assert Path(path) == feed_path
        calls.append("feed.xml")
        return "https://podcast.test/feed.xml"

    monkeypatch.setattr(r2_upload, "upload_file", upload)
    monkeypatch.setattr(r2_upload, "upload_feed", upload_feed)
    return module, calls, upload


def test_publish_site_uploads_dependencies_before_listings(publisher):
    module, calls, _ = publisher
    module._publish_site({})

    episode_keys = ["episodes/new-episode/index.html", "episodes/new-episode/"]
    for asset in ["images/podcast-bg.png", "thumbs/new-episode.webp",
                  "thumbs/archive/preview-400w.webp",
                  "thumbs/archive/preview-400w.avif", "viz/new-episode.html"]:
        assert calls.index(asset) < min(calls.index(k) for k in episode_keys)
    for listing in ["2026/10/index.html", "conference/research/index.html",
                    "conference/research/", "index.html", "feed.xml"]:
        assert max(calls.index(k) for k in episode_keys) < calls.index(listing)
    assert calls[-2:] == ["index.html", "feed.xml"]


def test_archive_previews_upload_with_content_type_and_immutable_cache(publisher):
    module, calls, upload = publisher
    module._publish_site({})
    for extension in ("webp", "avif"):
        options = upload.options[f"thumbs/archive/preview-400w.{extension}"]
        assert options["content_type"] == f"image/{extension}"
        assert options["cache_control"] == "public, max-age=31536000, immutable"
    assert "cache_control" not in upload.options["thumbs/new-episode.webp"]
    assert upload.options["episodes/new-episode/index.html"]["cache_control"] == "no-cache"


def test_publisher_reuses_matching_variants_but_repairs_changed_objects(publisher, monkeypatch):
    import hashlib

    module, calls, _ = publisher
    digest = hashlib.md5(b"generated content", usedforsecurity=False).hexdigest()

    class Client:
        def put_object(self, **kwargs):
            assert kwargs["Key"] == "published-coverage.json"
            return {}

        def get_paginator(self, operation):
            assert operation == "list_objects_v2"
            return self

        def paginate(self, **kwargs):
            if kwargs["Prefix"] != "thumbs/":
                return [{"Contents": []}]
            return [{"Contents": [
                {"Key": "thumbs/archive/preview-400w.webp", "ETag": f'"{digest}"',
                 "Size": len(b"generated content")},
                {"Key": "thumbs/archive/preview-400w.avif", "ETag": '"different"',
                 "Size": len(b"generated content")},
            ]}]

    monkeypatch.setattr(r2_upload, "get_r2_client", Client)
    module._publish_site({})
    assert "thumbs/archive/preview-400w.webp" not in calls
    assert "thumbs/archive/preview-400w.avif" in calls
    assert "thumbs/new-episode.webp" in calls
    assert calls[-1] == "feed.xml"


@pytest.mark.parametrize("failed_key", [
    "thumbs/new-episode.webp", "viz/new-episode.html",
    "thumbs/archive/preview-400w.webp", "thumbs/archive/preview-400w.avif",
    "episodes/new-episode/index.html", "episodes/new-episode/",
    "2026/10/index.html", "conference/research/index.html",
    "conference/research/",
])
def test_failed_dependency_preserves_published_listings(
        publisher, monkeypatch, failed_key):
    module, calls, upload = publisher

    def fail_upload(client, path, key, **kwargs):
        if key == failed_key:
            raise RuntimeError("dependency upload failed")
        return upload(client, path, key, **kwargs)

    monkeypatch.setattr(r2_upload, "upload_file", fail_upload)
    with pytest.raises(RuntimeError, match="dependency upload failed"):
        module._publish_site({})
    assert not {"index.html", "feed.xml"} & set(calls)


def test_episode_publish_does_not_upload_feed_before_site(
        publisher, monkeypatch, tmp_path):
    import db
    import viz_gen

    module, calls, _ = publisher
    audio = tmp_path / "public/2026/10/new-episode.mp3"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"audio")
    db_path = tmp_path / "papers.db"
    conn = db.get_connection(db_path)
    db.init_db(conn)
    episode_id = db.insert_podcast(
        conn, "New Episode", "2026-10-09", audio_file=str(audio))
    conn.close()
    monkeypatch.setattr(module, "get_connection",
                        lambda: db.get_connection(db_path))
    monkeypatch.setattr(module, "_find_episode_by_draft", lambda draft: {
        "id": episode_id, "title": "New Episode", "audio_file": str(audio),
    })
    monkeypatch.setattr(r2_upload, "publish_episode", lambda *a, **kw: {})
    monkeypatch.setattr(viz_gen, "generate_viz", lambda *a, **kw: None)

    def fail_site(config):
        raise RuntimeError("page upload failed")

    monkeypatch.setattr(module, "_publish_site", fail_site)
    with pytest.raises(RuntimeError, match="page upload failed"):
        module._publish_episode({}, draft=str(audio.with_suffix("")))
    assert "feed.xml" not in calls


def test_matching_episode_pages_and_aliases_are_reused(publisher, monkeypatch):
    import hashlib

    module, calls, _ = publisher
    digest = hashlib.md5(b"generated content", usedforsecurity=False).hexdigest()

    class Client:
        def put_object(self, **kwargs):
            assert kwargs["Key"] == "published-coverage.json"
            return {}

        def get_paginator(self, operation):
            return self

        def paginate(self, **kwargs):
            assert not kwargs["Prefix"].startswith("private")
            if kwargs["Prefix"] != "episodes/":
                return [{"Contents": []}]
            return [{"Contents": [
                {"Key": key, "ETag": f'"{digest}"', "Size": len(b"generated content")}
                for key in ["episodes/new-episode/index.html", "episodes/new-episode/"]
            ]}]

    monkeypatch.setattr(r2_upload, "get_r2_client", Client)
    module._publish_site({})
    assert "episodes/new-episode/index.html" not in calls
    assert "episodes/new-episode/" not in calls
    assert calls[-2:] == ["index.html", "feed.xml"]


def test_old_month_draft_records_the_actual_publication_paths(publisher, monkeypatch, tmp_path):
    import db
    import viz_gen
    from datetime import date

    module, _, _ = publisher
    draft = tmp_path / "drafts/2000/01/old-draft.mp3"
    draft.parent.mkdir(parents=True)
    draft.write_bytes(b"audio")
    draft.with_suffix(".png").write_bytes(b"cover")
    draft.with_suffix(".json").write_text('{"sources": []}')
    database = tmp_path / "papers.db"
    conn = db.get_connection(database)
    db.init_db(conn)
    episode_id = db.insert_podcast(conn, "Old Draft", "2000-01-01",
        audio_file=str(draft), image_file=str(draft.with_suffix(".png")))
    conn.close()
    monkeypatch.setattr(module, "get_connection", lambda: db.get_connection(database))
    monkeypatch.setattr(module, "_find_episode_by_draft", lambda d: {
        "id": episode_id, "title": "Old Draft", "audio_file": str(draft),
        "image_file": str(draft.with_suffix(".png"))})
    monkeypatch.setattr(r2_upload, "publish_episode", lambda *a, **k: {})
    monkeypatch.setattr(viz_gen, "generate_viz", lambda *a, **k: None)
    monkeypatch.setattr(module, "_publish_site", lambda *a: None)
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)

    module._publish_episode({}, draft=str(draft.with_suffix("")))

    conn = db.get_connection(database)
    row = conn.execute("SELECT audio_file,image_file FROM podcasts WHERE id=?",
                       (episode_id,)).fetchone()
    public = tmp_path / "public" / date.today().strftime("%Y/%m")
    assert Path(row["audio_file"]) == public / "old-draft.mp3"
    assert Path(row["image_file"]) == public / "old-draft.png"
    assert Path(row["audio_file"]).read_bytes() == b"audio"
    assert Path(row["image_file"]).read_bytes() == b"cover"
    assert not draft.exists()
    conn.close()


def test_missing_audio_fails_instead_of_recording_a_successful_publish(publisher, monkeypatch):
    module, _, _ = publisher
    monkeypatch.setattr(module, "_find_episode_by_draft", lambda d: {
        "id": 1, "title": "Missing", "audio_file": "/nonexistent/episode.mp3"})
    with pytest.raises(FileNotFoundError, match="Audio file not found"):
        module._publish_episode({}, draft="missing")
