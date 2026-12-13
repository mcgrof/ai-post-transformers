"""Static, public package catalog. No request is forwarded to a build host."""

import html
import json
from pathlib import Path
import shutil
import time
import zipfile

from .factory import admit
from .releases import CONVERTER_COMMIT, PUBLIC_ORIGIN, save_release
from .store import digest, encoded


def public_approvals(queue, job, published):
    return [
        dict(a, **published[a["audio_basename"]])
        for a in queue.approvals(job["id"])
        if a.get("approved")
        and a.get("visibility") == "public"
        and a.get("audio_basename") in published
    ]


def page(title, body):
    return (
        "<!doctype html><html lang=en><meta charset=utf-8>"
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title)} · AI Post Transformers</title>"
        "<style>body{background:#101827;color:#e5edf7;font:17px/1.6 system-ui;"
        "max-width:1050px;margin:auto;padding:24px}a{color:#78d9ff}h1,h2{line-height:1.2}"
        "article{padding:20px;margin:20px 0;background:#192539;border-radius:12px}"
        "pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#0c1422;padding:16px}"
        "small{color:#b9c7da}code{overflow-wrap:anywhere}</style>"
        '<nav><a href="/">Podcast</a> · <a href="/aipt/">Paper tools</a></nav>'
        f"<main>{body}</main></html>"
    )


def catalog(queue, corpus, published, converter_root, python):
    """Stage admitted packages and render only feed-confirmed public episodes."""
    root = queue.directory / "site"
    root.mkdir(parents=True, exist_ok=True)
    (root / "aipt").mkdir(exist_ok=True)
    entries, uploads, links, registrations = [], [], {}, []
    for job in queue.jobs():
        approvals = public_approvals(queue, job, published)
        if not approvals:
            continue
        entry = dict(
            paper_key=job["paper_key"],
            title=job["paper_title"],
            source_url=job["source_url"],
            state=job["state"],
            reason=job.get("reason", "Build queued"),
            reason_code=job.get("reason_code"),
            evidence=job.get("evidence", []),
            episodes=[{k: a[k] for k in ("title", "url")} for a in approvals],
        )
        if job["state"] == "waiting_knlp":
            entry.update(
                reason="Awaiting a tested cross-model KV implementation",
                reason_code="knlp_pending",
            )
        if job["state"] in {"package_ready", "published"}:
            if job.get("kv_sharing"):
                entry["kv_sharing"] = job["kv_sharing"]
            result = admit(
                job["project"],
                Path(converter_root) / "skills/paper2agent/paper2mcp",
                python,
            )
            if job["package_sha256"] != result["sha256"]:
                raise ValueError("Admitted archive changed")
            release = (
                "method-" + digest(encoded([job["paper_key"], result["sha256"]]))[:16]
            )
            key = f"aipt/packages/{job['paper_key']}-{release}.zip"
            archive = root / key
            archive.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(result["archive"], archive)
            detail = f"aipt/papers/{job['paper_key']}/{release}/index.html"
            docs = f"aipt/papers/{job['paper_key']}/{release}/USAGE.md"
            with zipfile.ZipFile(archive) as z:
                usage = z.read(
                    next(n for n in z.namelist() if n.endswith("USAGE.md"))
                ).decode()
            for key_path, content in [(docs, usage)]:
                file = root / key_path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(content)
            entry.update(
                state="published",
                release_id=release,
                transport="stdio",
                package_url=PUBLIC_ORIGIN + "/" + key,
                package_sha256=result["sha256"],
                docs_url=PUBLIC_ORIGIN + "/" + docs,
                catalog_url=PUBLIC_ORIGIN + "/" + detail.removesuffix("index.html"),
                code_repository=result["repository"]["url"],
                code_commit=result["repository"].get("commit"),
                tools=result["tools"],
                verified_at=result["verified_at"],
            )
            demo = next(c for c in result["cases"] if not c.get("error_contains"))
            entry["demo"] = {
                k: demo[k]
                for k in ("tool", "arguments", "expected_subset")
                if k in demo
            }
            (root / detail).write_text(
                page(
                    entry["title"],
                    f"<h1>{html.escape(entry['title'])}</h1><p>Validated local stdio MCP package. "
                    "Download and run it on your own computer; this site serves files only.</p>"
                    f'<p><a href="/{key}">Download ZIP</a> · <a href="/{docs}">Usage guide</a></p>'
                    f"<p>SHA-256: <code>{entry['package_sha256']}</code></p>"
                    "<h2>Tested demo</h2><p>Run the demo in the usage guide. This is a saved, "
                    "source-verified MCP call and its expected output.</p>"
                    f"<pre>{html.escape(json.dumps(entry['demo'], indent=2))}</pre>"
                    f"<h2>Installation and scope</h2><pre>{html.escape(usage)}</pre>",
                )
            )
            uploads.extend([key, detail, docs])
            manifest = dict(
                entry,
                status="published",
                endpoint=None,
                auth="local_process",
                capability="verified_operation",
                package_file=archive.name,
                converter="Paper2Agent Paper2MCP",
                converter_commit=CONVERTER_COMMIT,
                last_successful_check=result["verified_at"],
                limitations=job["reason"],
                episode_snapshot=[
                    dict(key=a.get("guid", a["url"]), title=a["title"], url=a["url"])
                    for a in approvals
                ],
            )
            for episode in manifest["episode_snapshot"]:
                slug = episode["url"].rstrip("/").rsplit("/", 1)[-1]
                links.setdefault(slug, []).append(
                    dict(manifest, paper_key=job["paper_key"])
                )
            registrations.append(manifest)
        entries.append(entry)
    payload = dict(
        schema_version=1, transport="stdio", generated_at=time.time(), papers=entries
    )
    cards = []
    for e in entries:
        label = (
            "Download and demo"
            if e["state"] == "published"
            else e["state"].replace("_", " ")
        )
        url = e.get("catalog_url", e["source_url"])
        cards.append(
            f"<article><h2><a href=\"{html.escape(url, quote=True)}\">{html.escape(e['title'])}</a></h2>"
            f"<p><strong>{html.escape(label)}</strong> — {html.escape(e['reason'])}</p></article>"
        )
    (root / "aipt/index.html").write_text(
        page(
            "Paper tools",
            "<h1>Paper tools</h1>"
            "<p>Run tools from podcast papers in your own MCP client. Download a validated "
            "stdio package and follow its demo. These servers run locally on your computer.</p>"
            "<p>Each package identifies its implementation and scope, checked against the "
            "source and tested after a clean installation. No hosted MCP endpoint is provided.</p>"
            '<p><a href="/aipt/catalog.json">Machine-readable catalog</a></p>'
            + "".join(cards),
        )
    )
    (root / "aipt/catalog.json").write_text(encoded(payload))
    (root / "episode-links.json").write_text(
        encoded(dict(schema_version=1, episodes=links))
    )
    (root / "registrations.json").write_text(encoded(registrations))
    uploads.extend(["aipt/index.html", "aipt/catalog.json"])
    return payload, root, uploads


def publish_catalog(queue, corpus, published, converter_root, python, client, bucket):
    payload, root, keys = catalog(queue, corpus, published, converter_root, python)
    # Dependencies first, then index. A failed upload never advertises a missing package.
    for key in keys:
        content_type = (
            "application/zip"
            if key.endswith(".zip")
            else (
                "text/html; charset=utf-8"
                if key.endswith(".html")
                else (
                    "application/json"
                    if key.endswith(".json")
                    else "text/markdown; charset=utf-8"
                )
            )
        )
        client.put_object(
            Bucket=bucket,
            Key=key,
            Body=(root / key).read_bytes(),
            ContentType=content_type,
            CacheControl="public,max-age=300",
        )
    for manifest in json.loads((root / "registrations.json").read_text()):
        corpus.upsert_paper(
            manifest["source_url"], manifest["title"], visibility="public"
        )
        for episode in manifest["episode_snapshot"]:
            with corpus.connection() as c:
                exists = c.execute(
                    "SELECT 1 FROM episodes WHERE key=?", (episode["key"],)
                ).fetchone()
            if not exists:
                corpus.upsert_episode(
                    episode["key"],
                    episode["title"],
                    episode["url"],
                    "",
                    [manifest["paper_key"]],
                    visibility="public",
                )
        save_release(
            corpus,
            manifest["release_id"],
            manifest["paper_key"],
            "published",
            "verified_operation",
            manifest,
        )
    for job in queue.jobs():
        if job["state"] == "package_ready" and public_approvals(queue, job, published):
            queue.update_ready(job["id"], state="published")
    destination = corpus.directory / "public-catalog.json"
    new_links = (root / "episode-links.json").read_bytes()
    if not destination.exists() or destination.read_bytes() != new_links:
        (queue.directory / "site-refresh-pending").touch()
        temporary = destination.with_suffix(".tmp")
        temporary.write_bytes(new_links)
        temporary.replace(destination)
    return payload
