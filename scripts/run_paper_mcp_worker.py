#!/usr/bin/env python3
"""Pick up public approvals, convert one paper, then publish static artifacts."""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from aipt.build_queue import BuildQueue
from aipt.config import enabled, settings, state_directory
from aipt.factory import build_one, intake, refresh_approvals
from aipt.kv_sharing import seen
from aipt.package_catalog import publish_catalog
from aipt.store import Corpus
from scripts.queue_store import SQLiteQueueStore


def public_feed(root):
    """A source approval does not make a private draft publicly distributable."""
    result = {}
    feed = root / "podcasts/feed.xml"
    if not feed.exists():
        return result
    for item in ET.parse(feed).findall("./channel/item"):
        enclosure = item.find("enclosure")
        url = item.findtext("link")
        if not url and item.findtext("title"):
            from rss import _slug_from_title

            url = (
                "https://podcast.do-not-panic.com/episodes/"
                + _slug_from_title(item.findtext("title"))
                + "/"
            )
        if (
            enclosure is not None
            and url
            and url.startswith("https://podcast.do-not-panic.com/episodes/")
        ):
            result[Path(enclosure.get("url", "")).name] = dict(
                url=url, title=item.findtext("title"), guid=item.findtext("guid") or url
            )
    return result


def episode_rows(root):
    connection = sqlite3.connect(f"file:{root / 'papers.db'}?mode=ro", uri=True)
    try:
        connection.row_factory = sqlite3.Row
        return [dict(r) for r in connection.execute("SELECT * FROM podcasts")]
    finally:
        connection.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    base = Path.home() / ".local/state/ai-post-transformers"
    parser.add_argument("--queue-db", type=Path, default=base / "queue.db")
    parser.add_argument("--build-dir", type=Path, default=base / "aipt/builds")
    parser.add_argument(
        "--converter-root", type=Path, default=base / "aipt/paper2agent"
    )
    parser.add_argument("--project-root", type=Path, default=ROOT)
    parser.add_argument("--intake-only", action="store_true")
    parser.add_argument("--publish-only", action="store_true")
    args = parser.parse_args(argv)
    if not enabled() or not settings().get("build_on_approval", False):
        print("Paper MCP approval builds disabled")
        return 0
    queue = BuildQueue(args.build_dir)
    # The regular podcast worker owns the R2 bridge; this worker never modifies
    # submission/publish-job leases and never competes for that work.
    jobs = SQLiteQueueStore(args.queue_db).list_jobs()
    enqueued = intake(
        queue, jobs, episode_rows(args.project_root), candidates=seen(args.project_root)
    )
    print(json.dumps(dict(approvals=len(enqueued))))
    if args.intake_only:
        return 0
    from scripts.publish_job_store import R2PublishJobStore

    approval_store = R2PublishJobStore()
    refresh_approvals(queue, approval_store)
    error = None
    if not args.publish_only:
        try:
            result = build_one(queue, args.converter_root, sys.executable)
            print(json.dumps(result))
        except Exception as exc:
            error = exc
            print(f"Paper MCP build failed: {type(exc).__name__}", file=sys.stderr)
    from r2_upload import get_r2_client

    refresh_approvals(queue, approval_store)
    published = public_feed(args.project_root)
    for episode in episode_rows(args.project_root):
        if episode.get("visibility", "public") != "public":
            published.pop(Path(episode.get("audio_file") or "").name, None)
    payload = publish_catalog(
        queue,
        Corpus(state_directory()),
        published,
        args.converter_root,
        sys.executable,
        get_r2_client(),
        os.environ.get("R2_BUCKET", "ai-post-transformers"),
    )
    print(json.dumps(dict(catalog_papers=len(payload["papers"]))))
    pending = queue.directory / "site-refresh-pending"
    if pending.exists():
        lock = (
            Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
            / "podcast-worker.lock"
        )
        refreshed = subprocess.run(
            [
                "flock",
                "-n",
                "-E",
                "75",
                str(lock),
                sys.executable,
                "gen-podcast.py",
                "publish-site",
            ],
            cwd=args.project_root,
            timeout=1800,
        )
        if refreshed.returncode == 0:
            pending.unlink(missing_ok=True)
        else:
            print("Site refresh pending; will retry on the next cycle", file=sys.stderr)
    return 1 if error else 0


if __name__ == "__main__":
    raise SystemExit(main())
