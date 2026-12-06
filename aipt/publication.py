"""Export only public, validated paper links for static episode pages."""

import html
import json

from .config import enabled, settings, state_directory


def export_catalog(corpus):
    releases = [
        r
        for r in corpus.mcp_list()["releases"]
        if r["status"] in ("live", "degraded", "published")
    ]
    links = {}
    for release in releases:
        for episode in release.get("episode_snapshot", []):
            slug = episode["url"].rstrip("/").rsplit("/", 1)[-1]
            links.setdefault(slug, []).append(
                {
                    k: release[k]
                    for k in (
                        "paper_key",
                        "release_id",
                        "title",
                        "status",
                        "capability",
                    )
                }
                | {"catalog_url": release.get("catalog_url")}
            )
    data = {
        "schema_version": 1,
        "corpus_revision": corpus.revision(),
        "episodes": links,
    }
    destination = corpus.directory / "public-catalog.json"
    temporary = destination.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, sort_keys=True))
    temporary.replace(destination)
    return {"releases": len(releases), "episodes_with_servers": len(links)}


def page_catalog():
    if not enabled() or not (
        settings().get("catalog_enabled", False)
        or settings().get("public_enabled", False)
    ):
        return {}
    try:
        return json.loads(
            (state_directory() / "public-catalog.json").read_text()
        ).get("episodes", {})
    except (OSError, ValueError):
        return {}


def episode_links(slug, catalog):
    releases = sorted(
        catalog.get(slug, []),
        key=lambda r: (
            r["capability"] == "knowledge_only",
            r["paper_key"],
            r["release_id"],
        ),
    )
    seen, links = set(), []
    for release in releases:
        if (
            release["status"] not in {"live", "published"}
            or release["paper_key"] in seen
        ):
            continue
        seen.add(release["paper_key"])
        url = release.get("catalog_url") or "/aipt/?paper=" + release["paper_key"]
        links.append(
            '<a href="'
            + html.escape(url, quote=True)
            + '">'
            + html.escape(release["title"])
            + "</a>"
        )
        if len(links) == 3:
            break
    return (
        '<div class="ep-paper-tools"><strong>Paper tools:</strong> '
        + " &middot; ".join(links)
        + "</div>"
        if links
        else ""
    )
