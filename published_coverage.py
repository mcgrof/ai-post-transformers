"""Match primary paper inputs to episodes present in the public RSS feed."""

import json
import os
from pathlib import Path
import re
import sqlite3
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
INDEX_KEY = "published-coverage.json"


def source_identity(value):
    try:
        u = urlsplit(value.strip())
        if u.scheme not in ("http", "https") or not u.hostname:
            return None
        if u.hostname in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
            match = re.fullmatch(
                r"/(?:abs|pdf|html)/((?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7}))(?:v\d+)?(?:\.pdf)?/?",
                u.path,
            )
            if match:
                return "arxiv:" + match[1]
        if u.hostname in {"doi.org", "www.doi.org", "dx.doi.org"}:
            match = re.fullmatch(
                r"/10\.48550/arxiv\.(\d{4}\.\d{4,5})(?:v\d+)?", u.path, re.I
            )
            if match:
                return "arxiv:" + match[1]
            return "doi:" + u.path.lstrip("/").lower()
        query = sorted(
            parse_qsl(u.query, keep_blank_values=True), key=lambda p: p[0]
        )
        if u.hostname == "papers.ssrn.com" and u.path == "/sol3/papers.cfm":
            paper_id = dict(query).get("abstract_id", "")
            if paper_id.isdigit():
                return "ssrn:" + paper_id
        return "url:" + urlunsplit(
            (
                u.scheme.lower(),
                u.netloc.lower(),
                u.path or "/",
                urlencode(query),
                "",
            )
        )
    except (ValueError, AttributeError):
        return None


def _urls(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = [value]
    return value if isinstance(value, list) else []


def build_index(root=ROOT, *, feed_path=None, db_path=None):
    root = Path(root)
    feed = Path(feed_path) if feed_path else root / "podcasts/feed.xml"
    index = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "papers": {},
    }
    if not feed.exists():
        return index
    items = ET.parse(feed).findall("./channel/item")
    by_audio = {}
    from rss import _slug_from_title

    slugs, episode_urls = {}, {}
    for item in items:
        title = re.sub(
            r"^Episode:\s*", "", (item.findtext("title") or "").strip()
        )
        slug = _slug_from_title(title)
        slugs[slug] = slugs.get(slug, 0) + 1
        suffix = "" if slugs[slug] == 1 else "-" + str(slugs[slug])
        episode_urls[id(item)] = (
            "https://podcast.do-not-panic.com/episodes/" + slug + suffix + "/"
        )
        enclosure = item.find("enclosure")
        if enclosure is not None and enclosure.get("url"):
            by_audio[Path(urlsplit(enclosure.get("url")).path).name] = item

    excluded = set()

    def add(urls, item, evidence):
        if id(item) in excluded:
            return
        episode = {
            "title": item.findtext("title") or "Published episode",
            "url": item.findtext("link") or episode_urls[id(item)],
            "published": item.findtext("pubDate") or "",
            "guid": item.findtext("guid") or "",
            "evidence": evidence,
        }
        if not episode["url"].startswith(
            "https://podcast.do-not-panic.com/episodes/"
        ):
            return
        for url in urls:
            identity = source_identity(url)
            if identity:
                found = index["papers"].setdefault(identity, [])
                if not any(e["guid"] == episode["guid"] for e in found):
                    found.append(episode)

    titles = {}
    database = Path(db_path) if db_path else root / "papers.db"
    if database.exists():
        with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as c:
            c.row_factory = sqlite3.Row
            links = {}
            for row in c.execute(
                "SELECT podcast_id,arxiv_id FROM podcast_papers"
            ):
                links.setdefault(row[0], []).append(
                    "https://arxiv.org/abs/" + row[1]
                )
            episodes = [
                dict(row) for row in c.execute("SELECT * FROM podcasts")
            ]
            for row in episodes:
                audio = row.get("audio_file") or ""
                if (
                    row.get("visibility") == "private"
                    or "drafts" in Path(audio).parts
                ):
                    item = by_audio.get(Path(audio).name)
                    if item is not None:
                        excluded.add(id(item))
            for row in episodes:
                row = dict(row)
                audio = row.get("audio_file") or ""
                if (
                    row.get("visibility") == "private"
                    or "drafts" in Path(audio).parts
                ):
                    continue
                item = by_audio.get(Path(audio).name)
                if item is not None:
                    add(
                        _urls(row.get("source_urls"))
                        + links.get(row["id"], []),
                        item,
                        "episode_inputs",
                    )
            for row in c.execute("SELECT title,arxiv_url FROM papers"):
                key = " ".join((row[0] or "").casefold().split())
                if len(key) >= 24 and source_identity(row[1] or ""):
                    titles.setdefault(key, set()).add(row[1])
    legacy = root / "legacy_manifest.json"
    if legacy.exists():
        for record in json.loads(legacy.read_text()):
            audio = (
                record.get("audio_url_r2") or record.get("r2_audio_key") or ""
            )
            item = by_audio.get(Path(urlsplit(audio).path).name)
            if item is not None and record.get("source_url"):
                add([record["source_url"]], item, "legacy_source")
    # Exact unique scholarly titles can recover legacy identities. Never infer
    # coverage from a bibliography or a related-paper mention in descriptions.
    for item in items:
        key = " ".join((item.findtext("title") or "").casefold().split())
        matches = titles.get(key, set())
        if len({source_identity(u) for u in matches}) == 1:
            add(matches, item, "exact_title")
    return index


def matches(urls, index):
    found = []
    seen = set()
    for url in urls:
        identity = source_identity(url)
        for episode in index["papers"].get(identity, []):
            key = (identity, episode["guid"])
            if key not in seen:
                found.append(dict(episode, source_identity=identity))
                seen.add(key)
    return found


def publish_index(client, *, root=ROOT, feed_path=None):
    index = build_index(root, feed_path=feed_path)
    client.put_object(
        Bucket=os.environ.get("ADMIN_BUCKET", "podcast-admin"),
        Key=INDEX_KEY,
        Body=json.dumps(index).encode(),
        ContentType="application/json",
    )
    return index
