#!/usr/bin/env python3
"""Build paper connectors or validate their already-deployed HTTP endpoints."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aipt.config import state_directory
from aipt.releases import build_knowledge, register_lora, validate_release
from aipt.store import Corpus


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=["build", "upload", "validate", "export", "register-lora"],
    )
    parser.add_argument("--state-dir", default=str(state_directory()))
    parser.add_argument("--paper")
    parser.add_argument("--project", help="Verified LoRA conversion directory")
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()
    corpus = Corpus(args.state_dir)
    results = []
    if args.action == "register-lora":
        if not args.project:
            parser.error("register-lora requires --project")
        result = register_lora(corpus, args.project)
        results = {
            k: result[k]
            for k in ("paper_key", "release_id", "status", "package_sha256")
        }
    elif args.action == "build":
        with corpus.connection() as c:
            papers = c.execute(
                "SELECT key FROM papers WHERE visibility='public' AND title NOT LIKE 'arXiv %' ORDER BY key"
            ).fetchall()
            previous = {r[0] for r in c.execute("SELECT id FROM releases")}
        new_releases = 0
        for row in papers:
            if args.paper and row[0] != args.paper:
                continue
            result = build_knowledge(corpus, row[0])
            results.append(
                {
                    k: result[k]
                    for k in ("paper_key", "release_id", "status", "reason")
                    if k in result
                }
            )
            if (
                result.get("release_id")
                and result["release_id"] not in previous
            ):
                new_releases += 1
            if new_releases >= args.limit:
                break
    else:
        releases = [
            r
            for r in corpus.mcp_list(paper=args.paper)["releases"]
            if r["status"] in ("package_ready", "live", "degraded")
        ]
        if args.action == "upload":
            from r2_upload import get_r2_client, upload_file

            client = get_r2_client()
            for release in releases:
                if not release.get("package_file"):
                    continue
                file = corpus.directory / "packages" / release["package_file"]
                url = upload_file(
                    client,
                    str(file),
                    "aipt/packages/" + file.name,
                    content_type="application/zip",
                )
                results.append(
                    {"release_id": release["release_id"], "package_url": url}
                )
        elif args.action == "validate":
            releases.sort(
                key=lambda r: (
                    bool(r.get("last_successful_check")),
                    r.get("last_successful_check") or "",
                )
            )

            async def run():
                for release in releases[: args.limit]:
                    results.append(
                        await validate_release(
                            corpus, release["paper_key"], release["release_id"]
                        )
                    )

            asyncio.run(run())
        elif args.action == "export":
            from aipt.publication import export_catalog

            results = export_catalog(corpus)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
