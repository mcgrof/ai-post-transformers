"""Ingest only podcast-owned source records and episode companions."""

import hashlib
import contextvars
import html
import json
import os
import re
import sqlite3
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

from .config import PROJECT_ROOT, enabled, settings, state_directory
from .store import Corpus, digest, encoded, source_identity

RUN_ID = contextvars.ContextVar("aipt_generation", default=None)


def begin_generation():
    """Give each episode its own approval boundary, including batch runs."""
    RUN_ID.set(uuid.uuid4().hex)


def generation_id():
    value = RUN_ID.get()
    if value is None:
        value = uuid.uuid4().hex
        RUN_ID.set(value)
    return value


def capture_source(url, text, *, path=None, content=None, suffix=".bin"):
    """Spool recoverable source inputs before a downloaded temporary file dies."""
    directory = state_directory()
    objects, pending = directory / "objects", directory / "pending"
    objects.mkdir(parents=True, exist_ok=True, mode=0o700)
    pending.mkdir(exist_ok=True, mode=0o700)
    if path:
        content, suffix = Path(path).read_bytes(), Path(path).suffix
    blob = None
    if content is not None:
        blob = digest(content) + suffix
        target = objects / blob
        if not target.exists():
            with tempfile.NamedTemporaryFile(dir=objects, delete=False) as f:
                staging = Path(f.name)
                f.write(content)
            staging.replace(target)
    job = dict(
        type="source",
        url=url,
        text=text,
        original_object=blob,
        run_id=generation_id(),
        captured_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    )
    target = pending / (digest(encoded([url, text, blob])) + ".json")
    with tempfile.NamedTemporaryFile(mode="w", dir=pending, delete=False) as f:
        staging = Path(f.name)
        f.write(encoded(job))
    staging.replace(target)
    replay_source(target)


def replay_source(job_path, corpus=None):
    job = json.loads(Path(job_path).read_text())
    corpus = corpus or Corpus(state_directory())
    original = job.get("original_object")
    if original and not re.fullmatch(r"[0-9a-f]{64}\.[a-zA-Z0-9]+", original):
        raise ValueError("Invalid retained source object")
    retain_source(
        job["url"],
        job["text"],
        corpus=corpus,
        path=corpus.objects / original if original else None,
        acquired_at=job["captured_at"],
        run_id=job.get("run_id"),
    )
    Path(job_path).unlink()


def retain_analysis(text, analysis):
    """Retain newly generated analysis without exposing an unapproved episode."""
    corpus = Corpus(state_directory())
    run = generation_id()
    return corpus.put_document(
        "analysis:" + run,
        "analysis",
        "Generated paper analysis",
        "aipt://generation/" + run,
        [
            {
                "text": encoded(analysis),
                "locator": {"type": "generated_analysis"},
            }
        ],
        visibility="unknown",
        owner=settings()["owner"],
        rights="podcast_owned",
        metadata={"run_id": run, "source_text_sha256": digest(text)},
    )


ARXIV_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf|html)/|arxiv:)(\d{4}\.\d{4,5}(?:v\d+)?)"
)
REVIEW_FIELDS = (
    "status",
    "why_now",
    "why_not_higher",
    "downgrade_reasons",
    "what_would_raise_priority",
    "one_sentence_episode_hook",
)
PUBLIC_TEXT_LICENSES = (
    "creativecommons.org/licenses/by/",
    "creativecommons.org/licenses/by-sa/",
    "creativecommons.org/publicdomain/zero/",
)


def redistributable(license_url):
    parts = urlsplit(license_url)
    return parts.hostname == "creativecommons.org" and parts.path.startswith(
        ("/licenses/by/", "/licenses/by-sa/", "/publicdomain/zero/")
    )


def plain(value):
    from bs4 import BeautifulSoup

    return BeautifulSoup(value or "", "html.parser").get_text(" ", strip=True)


def record_paper(corpus, record, *, owner="", visibility="public"):
    identity = (
        record.get("url") or record.get("arxiv_url") or record.get("arxiv_id")
    )
    if not identity:
        return None
    title = record.get("title", "")
    key = corpus.upsert_paper(
        identity,
        title,
        metadata={
            k: record[k]
            for k in (
                "authors",
                "published",
                "published_at",
                "code_url",
                "categories",
                "status",
                "source",
                "score",
                "public_interest_score",
                "quality_score",
                "memory_score",
            )
            if record.get(k)
        },
        visibility=visibility,
        owner=owner,
    )
    source_url = source_identity(identity)[1]
    date = record.get("published") or record.get("published_at") or ""
    abstract = record.get("abstract") or ""
    # Metadata remains useful even when the original full text was never retained.
    scope_key = "public" if visibility == "public" else "owner:" + owner
    logical = "metadata:" + key + ":" + scope_key
    with corpus.connection() as c:
        has_abstract = c.execute(
            "SELECT 1 FROM documents WHERE logical_key=? AND kind='abstract' AND active=1 AND retired=0",
            (logical,),
        ).fetchone()
    if abstract or not has_abstract:
        corpus.put_document(
            logical,
            "abstract" if abstract else "metadata",
            title or key,
            source_url,
            [
                {
                    "text": title
                    + "\n\n"
                    + (abstract[:800] if visibility == "public" else abstract),
                    "locator": {
                        "type": "abstract_excerpt" if abstract else "metadata"
                    },
                }
            ],
            papers=[key],
            visibility=visibility,
            owner=owner,
            rights="metadata",
            metadata={"date": date},
        )
    review = {k: record[k] for k in REVIEW_FIELDS if record.get(k)}
    if review:
        corpus.put_document(
            "review:" + key,
            "review",
            title or key,
            source_url,
            [
                {
                    "text": encoded(review),
                    "locator": {"type": "editorial_review"},
                }
            ],
            papers=[key],
            visibility=visibility,
            owner=owner,
            rights="podcast_owned",
            metadata={
                "date": date,
                "interpretation": "generated editorial review, not paper evidence",
            },
        )
    return key


def harvest(records):
    corpus = Corpus(state_directory())
    owner = settings()["owner"]
    for record in records:
        record_paper(corpus, record, owner=owner, visibility="public")


def publication(podcast_id):
    from db import get_connection, init_db, list_podcasts

    with get_connection() as c:
        init_db(c)
        episode = next(
            (e for e in list_podcasts(c) if e["id"] == podcast_id), None
        )
    if (
        episode
        and episode.get("published_at")
        and "/drafts/" not in (episode.get("audio_file") or "")
    ):
        ingest_episode(
            Corpus(state_directory()),
            episode,
            owner=settings()["owner"],
            published=True,
        )


def generation_metadata():
    return {"aipt_run_id": generation_id()} if enabled() else {}


def source_sections(path, text):
    """Preserve PDF pages when extractable; leave unknown locators explicit."""
    if path and Path(path).suffix.lower() == ".pdf":
        from pypdf import PdfReader

        pages = [
            {
                "text": page.extract_text() or "",
                "locator": {"type": "pdf_page", "page": i + 1},
            }
            for i, page in enumerate(PdfReader(path).pages)
        ]
        if any(p["text"].strip() for p in pages):
            return pages
    if path and Path(path).suffix.lower() in (".html", ".htm"):
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(Path(path).read_bytes(), "html.parser")
        main = soup.find("article") or soup.find("main") or soup.body or soup
        for unwanted in main.select("script,style,nav,footer,header,aside"):
            unwanted.decompose()
        sections, heading, paragraphs = [], None, []
        for element in main.find_all(
            ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "pre"]
        ):
            if element.name.startswith("h"):
                if paragraphs:
                    sections.append(
                        {
                            "text": "\n\n".join(paragraphs),
                            "locator": {
                                "type": "html_heading",
                                "heading": heading,
                                "page": None,
                            },
                        }
                    )
                heading, paragraphs = element.get_text(" ", strip=True), []
            value = element.get_text(" ", strip=True)
            if value:
                paragraphs.append(value)
        if paragraphs:
            sections.append(
                {
                    "text": "\n\n".join(paragraphs),
                    "locator": {
                        "type": "html_heading",
                        "heading": heading,
                        "page": None,
                    },
                }
            )
        if sections:
            return sections
    if path and Path(path).suffix.lower() in (".md", ".markdown", ".txt"):
        sections, title, lines, start = [], "", [], 1
        for line_number, line in enumerate(text.splitlines(), 1):
            if re.match(r"^#{1,6}\s", line):
                if lines:
                    sections.append(
                        {
                            "text": "\n".join(lines),
                            "locator": {
                                "type": "source_lines",
                                "heading": title or None,
                                "line": start,
                            },
                        }
                    )
                title, lines, start = line.lstrip("# "), [], line_number
            lines.append(line)
        if lines:
            sections.append(
                {
                    "text": "\n".join(lines),
                    "locator": {
                        "type": "source_lines",
                        "heading": title or None,
                        "line": start,
                    },
                }
            )
        return sections
    return [
        {
            "text": text,
            "locator": {
                "type": "source_text",
                "page": None,
                "timestamp": None,
            },
        }
    ]


def retain_source(
    url,
    text,
    *,
    path=None,
    corpus=None,
    owner=None,
    visibility="unknown",
    license_url="",
    acquired_at=None,
    run_id=None,
):
    """Retain newly acquired bytes and text with their actual acquisition time."""
    corpus = corpus or Corpus(state_directory())
    owner = owner if owner is not None else settings()["owner"]
    key, canonical, version = source_identity(url)
    corpus.upsert_paper(url, visibility=visibility, owner=owner)
    metadata = {
        "license_url": license_url,
        "acquisition": "download",
        "date": (acquired_at or time.strftime("%Y-%m-%d"))[:10],
        "input_text_sha256": digest(text),
        "run_id": run_id,
    }
    if path:
        sha, blob = corpus.retain_blob(
            Path(path).read_bytes(), Path(path).suffix.lower()
        )
        metadata.update(original_sha256=sha, original_object=blob)
    redistribution = redistributable(license_url)
    if visibility == "public" and not redistribution:
        visibility = "owner" if owner else "unknown"
    sections = source_sections(path, text)
    if visibility == "unknown":
        with corpus.connection() as c:
            previous = c.execute(
                """SELECT * FROM documents WHERE logical_key=? AND sha256=?
                         AND version=? AND retired=0 AND visibility IN ('public','owner')""",
                ("source:" + canonical, digest(encoded(sections)), version),
            ).fetchone()
        if previous and json.loads(previous["metadata"]).get(
            "original_sha256"
        ) == metadata.get("original_sha256"):
            return previous["id"]
    return corpus.put_document(
        "source:" + canonical,
        "source",
        key,
        canonical,
        sections,
        papers=[key],
        version=version,
        visibility=visibility,
        owner=owner,
        rights=license_url or "links_only",
        metadata=metadata,
        fetched_at=acquired_at,
    )


def promote_published_source(corpus, source, owner):
    """Approve retained source access only after a public episode cites it."""
    key, canonical, _ = source_identity(source)
    with corpus.connection() as c:
        rows = c.execute(
            """SELECT d.* FROM documents d JOIN document_papers dp
               ON dp.document_id=d.id WHERE dp.paper_key=? AND d.kind='source'
               AND d.active=1 AND d.retired=0""",
            (key,),
        ).fetchall()
    for row in rows:
        if row["source_url"] != canonical and not (
            key.startswith("arxiv-")
            and row["source_url"].startswith(
                "https://arxiv.org/abs/" + key[6:]
            )
        ):
            continue
        manifest = json.loads((corpus.objects / row["manifest"]).read_text())
        license_url = manifest["metadata"].get("license_url", "")
        public = redistributable(license_url)
        corpus.put_document(
            row["logical_key"],
            "source",
            row["title"],
            row["source_url"],
            manifest["sections"],
            papers=[key],
            version=row["version"],
            visibility="public" if public else "owner",
            owner=owner,
            rights=license_url or "links_only",
            metadata=manifest["metadata"],
            fetched_at=row["fetched_at"],
        )


def retain_failure(url, error, *, corpus=None, owner=None):
    corpus = corpus or Corpus(state_directory())
    owner = owner if owner is not None else settings()["owner"]
    key, canonical, version = source_identity(url)
    corpus.upsert_paper(url, visibility="owner", owner=owner)
    return corpus.put_document(
        "source:" + canonical,
        "source",
        key,
        canonical,
        [],
        papers=[key],
        version=version,
        visibility="owner",
        owner=owner,
        outcome="parse_failed",
        error=str(error)[:1000],
    )


def subtitle_sections(path):
    blocks = re.split(
        r"\n\s*\n", Path(path).read_text(errors="replace").strip()
    )
    sections = []
    for block in blocks:
        lines = block.splitlines()
        time_line = next(
            (i for i, line in enumerate(lines) if " --> " in line), None
        )
        if time_line is None:
            continue
        start, end = lines[time_line].split(" --> ", 1)
        sections.append(
            {
                "text": "\n".join(lines[time_line + 1 :]),
                "locator": {
                    "type": "published_subtitles",
                    "start": start,
                    "end": end,
                },
            }
        )
    return sections


def episode_sources(episode):
    try:
        urls = json.loads(episode.get("source_urls") or "[]")
    except (ValueError, TypeError):
        urls = []
    if not isinstance(urls, list):
        urls = []
    ids = set(ARXIV_RE.findall(episode.get("description") or ""))
    ids.update((episode.get("paper_ids") or "").split(","))
    urls.extend(
        "https://arxiv.org/abs/" + aid.strip() for aid in ids if aid.strip()
    )
    return list(
        dict.fromkeys(
            u
            for u in urls
            if isinstance(u, str) and u.startswith(("https://", "http://"))
        )
    )


def ingest_episode(
    corpus, episode, *, owner="", published=False, guid=None, url=None
):
    # Private podcasts and personal private-draft notes are never corpus inputs.
    if episode.get("visibility") == "private":
        basename = Path(episode.get("audio_file") or "").name
        with corpus.connection() as c:
            old = (
                c.execute(
                    "SELECT key FROM episodes WHERE json_extract(metadata,'$.audio_basename')=?",
                    (basename,),
                ).fetchall()
                if basename
                else []
            )
            keys = {r[0] for r in old} | ({guid} if guid else set())
            for key in keys:
                c.execute(
                    "UPDATE episodes SET visibility='unknown',owner='' WHERE key=?",
                    (key,),
                )
        for key in keys:
            corpus.retire("episode:" + key)
            corpus.retire("transcript:" + key)
        return "excluded_private_podcast"
    if not published:
        owner = episode.get("owner") or ""
        if not owner:
            return "excluded_unknown_owner"
    visibility = "public" if published else "owner"
    audio = episode.get("audio_file") or ""
    if published and "/drafts/" in audio:
        return "excluded_unpublished"
    title = episode.get("title") or "Untitled podcast"
    date = episode.get("publish_date") or ""
    if not guid:
        raw_guid = digest(audio or str(episode.get("id", "")))[:32]
        guid = f"{raw_guid[:8]}-{raw_guid[8:12]}-{raw_guid[12:16]}-{raw_guid[16:20]}-{raw_guid[20:32]}"
    if not url:
        from rss import _slug_from_title

        url = (
            "https://podcast.do-not-panic.com/episodes/"
            + _slug_from_title(title)
            + "/"
            if published
            else "aipt://draft/" + guid
        )
    papers = []
    for source in episode_sources(episode):
        paper = corpus.upsert_paper(source, visibility=visibility, owner=owner)
        papers.append(paper)
        if published:
            promote_published_source(corpus, source, owner)
    corpus.upsert_episode(
        guid,
        title,
        url,
        date,
        papers,
        metadata={
            "audio_url": episode.get("audio_url", ""),
            "audio_basename": Path(audio).name,
        },
        visibility=visibility,
        owner=owner,
    )
    corpus.put_document(
        "episode:" + guid,
        "episode",
        title,
        url,
        [
            {
                "text": title + "\n\n" + plain(episode.get("description")),
                "locator": {"type": "episode_description"},
            }
        ],
        papers=papers,
        episodes=[guid],
        visibility=visibility,
        owner=owner,
        rights="podcast_owned",
        metadata={"date": date},
    )
    if audio:
        path = Path(audio)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        srt, txt = path.with_suffix(".srt"), path.with_suffix(".txt")
        if srt.is_file():
            sections = subtitle_sections(srt)
        elif txt.is_file():
            sections = [
                {
                    "text": txt.read_text(errors="replace"),
                    "locator": {"type": "transcript", "timestamp": None},
                }
            ]
        else:
            sections = []
        sidecar = path.with_suffix(".json")
        if published and sidecar.is_file():
            run_id = json.loads(sidecar.read_text()).get("aipt_run_id")
            if run_id:
                with corpus.connection() as c:
                    analyses = c.execute(
                        "SELECT * FROM documents WHERE kind IN ('analysis','source') AND visibility='unknown' AND json_extract(metadata,'$.run_id')=?",
                        (run_id,),
                    ).fetchall()
                for row in analyses:
                    manifest = json.loads(
                        (corpus.objects / row["manifest"]).read_text()
                    )
                    linked = papers
                    if row["kind"] == "source":
                        linked = [
                            corpus.upsert_paper(
                                row["source_url"],
                                visibility="owner",
                                owner=owner,
                            )
                        ]
                    corpus.put_document(
                        row["logical_key"],
                        row["kind"],
                        title,
                        row["source_url"] if row["kind"] == "source" else url,
                        manifest["sections"],
                        papers=linked,
                        episodes=[guid],
                        visibility="owner",
                        owner=owner,
                        rights=row["rights"],
                        metadata=manifest["metadata"],
                        fetched_at=row["fetched_at"],
                        version=row["version"],
                    )
        if sections:
            corpus.put_document(
                "transcript:" + guid,
                "transcript",
                title,
                url,
                sections,
                papers=papers,
                episodes=[guid],
                visibility=visibility,
                owner=owner,
                rights="podcast_owned",
                metadata={
                    "date": date,
                    "interpretation": "generated discussion, not source-paper evidence",
                },
            )
    return "indexed"


def sync(corpus, project_root=PROJECT_ROOT, *, dry_run=False):
    """Resume an idempotent backfill without fetching or inventing missing inputs."""
    root = Path(project_root)
    report = {
        "papers": 0,
        "feed_episodes": 0,
        "drafts": 0,
        "errors": [],
        "unmapped_context_files": 0,
        "dry_run": dry_run,
    }
    owner = settings()["owner"]
    db_path = root / "papers.db"
    papers, drafts, episode_rows = [], [], []
    if db_path.exists():
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as c:
            c.row_factory = sqlite3.Row
            papers = [dict(r) for r in c.execute("SELECT * FROM papers")]
            episode_rows = [
                dict(r) for r in c.execute("SELECT * FROM podcasts")
            ]
            drafts = [
                r
                for r in episode_rows
                if "/drafts/" in (r.get("audio_file") or "")
            ]
    report["papers"] = len(papers)
    queue = root / "queue.json"
    if queue.exists():
        data = json.loads(queue.read_text())
        papers.extend(
            record
            for values in data.values()
            if isinstance(values, list)
            for record in values
        )
    local = {Path(r.get("audio_file") or "").name: r for r in episode_rows}
    companions = {
        file.stem: file.with_suffix(".mp3")
        for extension in ("*.txt", "*.srt")
        for file in (root / "public").rglob(extension)
    }
    feed_items = []
    for feed in [
        root / "podcasts/anchor_feed.xml",
        root / "podcasts/feed.xml",
    ]:
        if feed.exists():
            feed_items.extend(ET.parse(feed).findall("./channel/item"))
    report["feed_episodes"] = len(
        {
            item.findtext("guid") or item.findtext("title")
            for item in feed_items
        }
    )
    report["drafts"] = len(drafts)
    report["unmapped_context_files"] = len(
        list((root / ".claude/paper-context").glob("*.txt"))
    )
    if dry_run:
        return report
    report["pending_sources_replayed"] = 0
    for job in (corpus.directory / "pending").glob("*.json"):
        try:
            replay_source(job, corpus)
            report["pending_sources_replayed"] += 1
        except Exception as exc:
            report["errors"].append(
                {"source": job.name, "error": str(exc)[:300]}
            )
    public_keys = {
        source_identity(
            r.get("url") or r.get("arxiv_url") or r.get("arxiv_id", "")
        )[0]
        for r in papers
        if r.get("digest_date")
    }
    if queue.exists():
        public_keys.update(
            source_identity(
                r.get("url") or r.get("arxiv_url") or r.get("arxiv_id", "")
            )[0]
            for values in data.values()
            if isinstance(values, list)
            for r in values
        )
    for item in feed_items:
        public_keys.update(
            source_identity(aid)[0]
            for aid in ARXIV_RE.findall(item.findtext("description", ""))
        )
    for record in papers:
        try:
            key = source_identity(
                record.get("url")
                or record.get("arxiv_url")
                or record.get("arxiv_id", "")
            )[0]
            record_paper(
                corpus,
                record,
                owner=owner,
                visibility="public" if key in public_keys else "owner",
            )
        except Exception as exc:
            report["errors"].append(
                {"source": record.get("arxiv_id"), "error": str(exc)[:300]}
            )
    seen = set()
    for item in reversed(feed_items):
        guid = item.findtext("guid") or digest(item.findtext("title", ""))
        if guid in seen:
            continue
        seen.add(guid)
        enclosure = item.find("enclosure")
        audio_url = enclosure.get("url", "") if enclosure is not None else ""
        episode = dict(local.get(Path(audio_url).name, {}))
        current = Path(episode.get("audio_file") or "missing")
        if not current.is_absolute():
            current = root / current
        if (
            not current.with_suffix(".srt").exists()
            and not current.with_suffix(".txt").exists()
        ):
            alternate = companions.get(Path(audio_url).stem)
            if alternate:
                episode["audio_file"] = str(alternate)
        episode.update(
            title=item.findtext("title", ""),
            description=item.findtext("description", ""),
            publish_date=episode.get("publish_date")
            or item.findtext("pubDate", ""),
            audio_url=audio_url,
        )
        from rss import _slug_from_title

        canonical = (
            item.findtext("link")
            or "https://podcast.do-not-panic.com/episodes/"
            + _slug_from_title(episode["title"])
            + "/"
        )
        task_key = "feed:" + guid
        fingerprint = digest(encoded(episode))
        if episode.get("audio_file"):
            for suffix in (".srt", ".txt"):
                file = Path(episode["audio_file"]).with_suffix(suffix)
                if not file.is_absolute():
                    file = root / file
                if file.exists():
                    fingerprint += digest(file.read_bytes())
        with corpus.connection() as c:
            done = c.execute(
                "SELECT fingerprint,status FROM sync_tasks WHERE key=?",
                (task_key,),
            ).fetchone()
        if (
            done
            and done[0] == fingerprint
            and done[1] == "done"
            and not report["pending_sources_replayed"]
        ):
            continue
        try:
            ingest_episode(
                corpus,
                episode,
                owner=owner,
                published=True,
                guid=guid,
                url=canonical,
            )
            with corpus.connection() as c:
                c.execute(
                    "INSERT OR REPLACE INTO sync_tasks VALUES (?,?, 'done',NULL,?)",
                    (task_key, fingerprint, time.time()),
                )
        except Exception as exc:
            report["errors"].append({"source": guid, "error": str(exc)[:300]})
            with corpus.connection() as c:
                c.execute(
                    "INSERT OR REPLACE INTO sync_tasks VALUES (?,?,'failed',?,?)",
                    (task_key, fingerprint, str(exc)[:300], time.time()),
                )
    for draft in drafts:
        ingest_episode(corpus, draft, owner=owner)
    for episode in episode_rows:
        if episode.get("visibility") == "private":
            ingest_episode(corpus, episode, owner=owner)
    if not report["errors"]:
        with corpus.connection() as c:
            c.execute(
                "INSERT OR REPLACE INTO meta VALUES ('last_sync',?)",
                (
                    encoded(
                        {
                            "completed_at": time.strftime(
                                "%Y-%m-%dT%H:%M:%SZ", time.gmtime()
                            ),
                            "public_revision": corpus.revision(c),
                        }
                    ),
                ),
            )
    report["coverage"] = corpus.coverage()
    return report


def best_effort(action, *args, **kwargs):
    """Keep ingestion failures observable without stopping podcast production."""
    import sys

    if not enabled():
        return None
    try:
        return action(*args, **kwargs)
    except Exception as exc:
        print(f"[AIPT] ingestion pending: {exc}", file=sys.stderr)
        try:
            directory = state_directory()
            directory.mkdir(parents=True, exist_ok=True)
            with (directory / "pending.jsonl").open("a") as f:
                f.write(
                    encoded(
                        {
                            "action": action.__name__,
                            "error": str(exc)[:500],
                            "time": time.time(),
                        }
                    )
                    + "\n"
                )
        except OSError:
            pass
        return None
