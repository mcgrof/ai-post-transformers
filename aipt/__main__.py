"""Command-line access to retained podcast evidence and read-only MCP tools."""

import argparse
import json
import sys

from .config import PROJECT_ROOT, settings, state_directory
from .store import Corpus, CorpusError


def main(argv=None):
    parser = argparse.ArgumentParser(prog="aipt")
    parser.add_argument("--state-dir", default=str(state_directory()))
    parser.add_argument(
        "--scope", choices=["public", "owner"], default="public"
    )
    parser.add_argument(
        "--owner",
        help="Local authorized owner; never accepted by the public service",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser(
        "search", help="Search only retained podcast material"
    )
    search.add_argument("query", nargs="+")
    for name in [
        "kind",
        "paper",
        "episode",
        "date-from",
        "date-to",
        "availability",
    ]:
        search.add_argument("--" + name)
    search.add_argument("--limit", type=int, default=10)
    read = commands.add_parser("read", help="Read bounded text by document ID")
    read.add_argument("document")
    read.add_argument("--section")
    read.add_argument("--paper")
    grep = commands.add_parser("grep", help="Search inside a saved result set")
    grep.add_argument("pattern")
    grep.add_argument("--from", dest="set_id", required=True)
    grep.add_argument("--regex", action="store_true")
    grep.add_argument("--limit", type=int, default=20)
    paper = commands.add_parser(
        "paper", help="Inspect a paper's versions and episode links"
    )
    paper.add_argument("identity")
    commands.add_parser("status")
    builds = commands.add_parser(
        "builds", help="Inspect or retry local paper conversions"
    )
    builds.add_argument("action", choices=["list", "retry"], default="list", nargs="?")
    builds.add_argument("job_id", nargs="?")
    builds.add_argument("--build-dir", default=str(state_directory().parent / "builds"))
    commands.add_parser(
        "rebuild-index",
        help="Administrative index recovery from retained manifests",
    )
    results = commands.add_parser("results", help="Page a saved result set")
    results.add_argument("set_id")
    results.add_argument("--offset", type=int, default=0)
    results.add_argument("--limit", type=int, default=10)
    sync = commands.add_parser(
        "sync", help="Administrative incremental backfill"
    )
    sync.add_argument("--project-root", default=str(PROJECT_ROOT))
    sync.add_argument("--dry-run", action="store_true")
    mcp = commands.add_parser("mcp")
    mcp.add_argument(
        "action", choices=["list", "serve"], default="list", nargs="?"
    )
    mcp.add_argument("--paper")
    mcp.add_argument("--limit", type=int, default=20)
    mcp.add_argument("--offset", type=int, default=0)
    serve = commands.add_parser(
        "serve", help="Run the public read service on localhost"
    )
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    for sub in commands.choices.values():
        sub.add_argument(
            "--json",
            action="store_true",
            help="Return versioned JSON (default)",
        )
    args = parser.parse_args(argv)
    owner = (
        (args.owner or settings()["owner"]) if args.scope == "owner" else None
    )
    if args.scope == "owner" and not owner:
        parser.error("Owner scope requires a configured identity")
    corpus = Corpus(args.state_dir)
    try:
        if args.command == "search":
            result = corpus.search(
                " ".join(args.query),
                owner=owner,
                **{
                    k: getattr(args, k)
                    for k in (
                        "kind",
                        "paper",
                        "episode",
                        "date_from",
                        "date_to",
                        "availability",
                        "limit",
                    )
                }
            )
        elif args.command == "read":
            result = corpus.read(
                args.document,
                section=args.section,
                owner=owner,
                paper=args.paper,
            )
        elif args.command == "grep":
            result = corpus.grep(
                args.pattern,
                args.set_id,
                regex=args.regex,
                limit=args.limit,
                owner=owner,
            )
        elif args.command == "paper":
            result = corpus.paper(args.identity, owner=owner)
        elif args.command == "results":
            result = corpus.result_set(
                args.set_id, offset=args.offset, limit=args.limit, owner=owner
            )
        elif args.command == "status":
            result = corpus.status(owner)
        elif args.command == "builds":
            from .build_queue import BuildQueue

            queue = BuildQueue(args.build_dir)
            if args.action == "retry":
                if not args.job_id:
                    parser.error("builds retry requires a job ID")
                queue.retry(args.job_id)
            result = {"schema_version": 1, "jobs": queue.jobs()}
        elif args.command == "rebuild-index":
            result = corpus.rebuild_index()
        elif args.command == "sync":
            from .ingest import sync

            result = sync(corpus, args.project_root, dry_run=args.dry_run)
        elif args.command == "mcp":
            if args.action == "serve":
                from .mcp_server import run_stdio

                run_stdio(corpus, owner=owner, paper=args.paper)
                return 0
            result = corpus.mcp_list(
                paper=args.paper,
                limit=args.limit,
                offset=args.offset,
                summaries=True,
            )
        elif args.command == "serve":
            import uvicorn
            from .mcp_server import application

            uvicorn.run(application(corpus), host=args.host, port=args.port)
            return 0
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except CorpusError as exc:
        print(
            json.dumps(
                {
                    "schema_version": 1,
                    "errors": [{"code": exc.code, "message": str(exc)}],
                }
            )
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
