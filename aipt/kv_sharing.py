"""Route cross-model KV papers to one tested KNLP implementation."""

import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.parse import urlsplit
import zipfile

from research_labels import KV, classify_paper

from .store import digest, encoded, source_identity

CONTRACT = "knlp.kv-sharing.v1"
TOOLS = {
    "list_algorithms",
    "describe_algorithm",
    "list_tests",
    "list_profiles",
    "verify_algorithm",
    "evaluate",
    "get_run",
    "leaderboard",
    "propose_experiment",
}
SNAPSHOT = "queue.kv-sharing.json"


def signals(text):
    return classify_paper(text, "")["evidence"].get(KV, [])


def index():
    """Read only operator-provided bindings, never code paths from a paper."""
    bindings = {}
    if os.getenv("AIPT_KNLP_ROOT"):
        catalog = (
            Path(os.environ["AIPT_KNLP_ROOT"]) / "research/kv_sharing/catalog.json"
        )
        if catalog.is_file():
            for item in json.loads(catalog.read_text()).values():
                if item.get("paper_id"):
                    bindings[item["paper_id"]] = {"status": "pending"}
    if os.getenv("AIPT_KNLP_INDEX"):
        document = json.loads(Path(os.environ["AIPT_KNLP_INDEX"]).read_text())
        if document.get("schema_version") != 1 or not isinstance(
            document.get("papers"), dict
        ):
            raise ValueError("Invalid KNLP index")
        bindings.update(document["papers"])
    return bindings


def preference(row):
    revision = row["version"]
    return (int(revision[1:]) if revision.startswith("v") else 0, -row["priority"])


def scan(sections, bindings=None):
    """Use the same normalized arXiv IDs as the approved build queue."""
    candidates = {}
    if sections.get("schema_version") == 1:
        sections = {"research": sections["candidates"]}
    for section, papers in sections.items():
        for paper in papers:
            if paper.get("visibility", "public") != "public":
                continue
            key, url, version = source_identity(
                paper.get("arxiv_id") or paper.get("arxiv_url") or paper.get("url") or ""
            )
            for field in ("arxiv_id_versioned", "arxiv_url", "url"):
                linked = source_identity(paper.get(field) or "")
                if linked[0] == key and version == "unversioned":
                    key, url, version = linked
            if not key.startswith("arxiv-"):
                continue
            arxiv_id = key.removeprefix("arxiv-")
            title = paper.get("title") or ""
            binding = (bindings or {}).get(arxiv_id, {})
            fingerprint = digest(encoded([url, title, paper.get("abstract") or ""]))
            if (
                binding.get("status") == "unrelated"
                and binding.get("fingerprint", fingerprint) == fingerprint
                and binding.get("version", version) == version
            ):
                continue
            # The shared refresh already classified full abstracts. Only
            # legacy inputs need a local pass. Ignore manual editorial tags.
            research = paper.get("research") or classify_paper(
                title, paper.get("abstract") or ""
            )
            if KV not in research["labels"] and not binding:
                continue
            hits = research["evidence"].get(KV) or ["indexed"]
            title_cue = re.search(
                r"\b(?:kv|key[- ]value|droid ?speak|rare ?cache|swarm telepathy)\b",
                title,
                re.I,
            )
            priority = 1 if title_cue or binding else 2
            row = dict(
                arxiv_id=arxiv_id,
                source_url=url,
                title=title,
                section=section,
                priority=priority,
                signals=hits,
                classifier_version=research["version"],
                version=version,
                fingerprint=fingerprint,
            )
            previous = candidates.get(arxiv_id)
            if previous is None or preference(row) > preference(previous):
                candidates[arxiv_id] = row
    return dict(
        schema_version=1,
        candidates=sorted(
            candidates.values(), key=lambda row: (row["priority"], row["arxiv_id"])
        ),
    )


def seen(root):
    path = Path(root) / SNAPSHOT
    if path.is_file():
        return set(json.loads(path.read_text())["seen"])
    # Support operator checkouts predating the first sidecar.
    data = Path(root) / "queue/research.json"
    if not data.is_file():
        data = Path(root) / "queue.json"
    if data.is_file():
        return {r["arxiv_id"] for r in scan(json.loads(data.read_text()))["candidates"]}
    return set()


def snapshot(sections, root):
    # Drafts drop out of the next editorial queue. Keep just their identities
    # so a later approval cannot accidentally select the generic converter.
    path = Path(root) / SNAPSHOT
    result = scan(sections)
    result["seen"] = sorted(seen(root) | {r["arxiv_id"] for r in result["candidates"]})
    with tempfile.NamedTemporaryFile("w", dir=root, delete=False) as tmp:
        json.dump(result, tmp, indent=2)
    Path(tmp.name).replace(path)


def route(url, title, candidates, bindings):
    key, _, version = source_identity(url)
    if not key.startswith("arxiv-"):
        return None
    paper = key.removeprefix("arxiv-")
    record = bindings.get(paper)
    if record is None:
        if paper not in candidates and not signals(title):
            return None
        record = {"status": "pending"}
    if version != "unversioned" and record.get("version", version) != version:
        return dict(paper_id=paper, status="pending")
    status = record.get("status")
    if status in {"pending", "unrelated"}:
        return dict(paper_id=paper, status=status)
    if status != "ready":
        raise ValueError("Unknown KNLP status")
    checks = dict(
        algorithm=r"[a-z][a-z0-9_\-]{0,79}",
        knlp_commit=r"[a-f0-9]{40}",
        evidence_sha256=r"[a-f0-9]{64}",
    )
    if any(
        not re.fullmatch(pattern, record.get(field, ""))
        for field, pattern in checks.items()
    ):
        raise ValueError("Invalid KNLP algorithm, commit or evidence digest")
    evidence = urlsplit(record.get("evidence_url", ""))
    if (
        evidence.scheme != "https"
        or evidence.netloc != "knlp.io"
        or not evidence.path.startswith("/")
        or evidence.query
        or evidence.fragment
    ):
        raise ValueError("Require a public KNLP evidence URL")
    return dict(
        paper_id=paper,
        status=status,
        evidence_url=evidence.geturl(),
        **{field: record[field] for field in checks}
    )


def check_evidence(binding):
    sha = binding["evidence_sha256"]
    data = Path(os.environ["AIPT_KNLP_INDEX"]).with_name(sha + ".json").read_bytes()
    if digest(data) != sha:
        raise ValueError("KNLP evidence digest mismatch")
    report = json.loads(data)
    expected = dict(
        schema="knlp.kv-sharing.evidence.v1",
        status="completed",
        algorithm_id=binding["algorithm"],
        paper_id=binding["paper_id"],
        knlp_commit=binding["knlp_commit"],
    )
    if (
        any(report.get(k) != v for k, v in expected.items())
        or report.get("device") not in {"cuda", "rocm"}
        or not re.fullmatch("[0-9a-f]{32}", report.get("run_id", ""))
        or not report.get("rows")
    ):
        raise ValueError(
            "Missing completed KNLP GPU evidence for this paper and revision"
        )
    for row in report["rows"]:
        if (
            type(row.get("n")) is not int
            or row["n"] < 1
            or not row.get("metric")
            or not all(
                type(row.get(k)) in (int, float) and math.isfinite(row[k])
                for k in ("native", "candidate")
            )
        ):
            raise ValueError("Expected paired KNLP GPU measurements")


def stage(binding, destination):
    """Build only the locally trusted revision, without the worker credentials."""
    if not binding or binding["status"] != "ready":
        raise ValueError("KNLP implementation pending")
    check_evidence(binding)
    destination = Path(destination).absolute()
    if destination.exists():
        raise FileExistsError(destination)
    repo = Path(os.environ["AIPT_KNLP_ROOT"]).resolve(strict=True)
    algorithm = binding["algorithm"]
    with tempfile.TemporaryDirectory() as temp:
        source = Path(temp) / "source"
        source.mkdir()
        archive = Path(temp) / "source.tar"
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "archive",
                "--output=" + str(archive),
                binding["knlp_commit"],
                "research/kv_sharing",
                "research/kv_translate",
                "research/droidspeak",
                "COPYING",
                "LICENSE",
                "LICENSES",
            ],
            check=True,
            timeout=120,
        )
        with tarfile.open(archive) as tar:
            tar.extractall(source, filter="data")
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-s",
                "-m",
                "research.kv_sharing.build",
                "--algorithm",
                algorithm,
                "--out",
                str(destination),
            ],
            cwd=source,
            env={"HOME": temp, "PATH": os.defpath},
            stdout=subprocess.PIPE,
            check=True,
            timeout=120,
        )
    files = {}
    for path in destination.rglob("*"):
        if path.is_symlink():
            raise ValueError("No links in a standalone KNLP package")
        if path.is_file():
            files[path.relative_to(destination).as_posix()] = digest(path.read_bytes())
    manifest = json.loads((destination / "manifest.json").read_text())
    if (
        manifest.get("schema") != CONTRACT
        or manifest.get("algorithms") != [algorithm]
        or manifest.get("paper_ids") != {algorithm: binding["paper_id"]}
        or set(manifest.get("tools", [])) != TOOLS
        or "requirements.txt" not in files
        or manifest.get("files")
        != {k: v for k, v in files.items() if k != "manifest.json"}
    ):
        raise ValueError("Incompatible or modified KNLP single-paper build")
    return files


def check_delivery(result, binding, files):
    """Tie the independently verified ZIP to the exact staged implementation."""
    with zipfile.ZipFile(result["archive"]) as package:
        members = [name for name in package.namelist() if not name.endswith("/")]
        roots = [
            n.removesuffix("manifest.json")
            for n in members
            if n == "knlp/manifest.json" or n.endswith("/knlp/manifest.json")
        ]
        if len(roots) != 1:
            raise ValueError("Expected one embedded KNLP bundle")
        root = roots[0]
        bundled = {
            n[len(root) :]: digest(package.read(n))
            for n in members
            if n.startswith(root)
        }
        if bundled != files or any(
            n.endswith((".py", ".pyc", ".so", ".whl"))
            for n in members
            if not n.startswith(root)
        ):
            raise ValueError("Unexpected code or modified KNLP delivery")
    tools = {tool["name"] for tool in result["tools"]}
    cases = [case for case in result["cases"] if not case.get("error_contains")]
    if (
        tools != TOOLS
        or not any(c["tool"] == "list_algorithms" for c in cases)
        or not any(
            c["tool"] == "verify_algorithm"
            and c.get("arguments", {}).get("algorithm_id") == binding["algorithm"]
            for c in cases
        )
    ):
        raise ValueError("Missing KNLP tools or independent acceptance cases")


def usage(directory, started, staged, converted):
    """Measure elapsed phases and reported token counts without retaining text."""
    end = time.monotonic()
    counts = {}
    log = directory / "agent-events.jsonl"
    if log.is_file() and not log.is_symlink():
        with log.open(errors="replace") as events:
            for line in events:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict) or event.get("type") != "turn.completed":
                    continue
                fields = event.get("usage")
                if not isinstance(fields, dict):
                    continue
                for key in (
                    "input_tokens",
                    "cached_input_tokens",
                    "output_tokens",
                    "reasoning_output_tokens",
                ):
                    if type(fields.get(key)) is int and fields[key] >= 0:
                        counts[key] = counts.get(key, 0) + fields[key]
    return dict(
        stage_seconds=(staged or end) - started,
        conversion_seconds=(converted or end) - staged if staged else None,
        admission_seconds=end - converted if converted else None,
        tokens=counts,
    )


async def probe(root, python):
    """Exercise a trusted, staged server from AIPT's separate MCP client."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    manifest = json.loads((root / "manifest.json").read_text())
    (algorithm,) = manifest["algorithms"]
    with tempfile.TemporaryDirectory() as home:
        params = StdioServerParameters(
            command=str(python.absolute()),
            args=["-B", "-m", "research.kv_sharing"],
            cwd=root,
            env={"HOME": home},
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                inventory = await session.list_tools()
                if {t.name for t in inventory.tools} != TOOLS:
                    raise ValueError("Unexpected KNLP tools")

                def failed(reply):
                    # The KNLP package and the AIPT client use separate SDKs.
                    return (
                        reply.is_error if hasattr(reply, "is_error") else reply.isError
                    )

                async def call(name, **args):
                    reply = await session.call_tool(name, args)
                    if failed(reply):
                        raise ValueError("Failed KNLP call: " + name)
                    return json.loads(reply.content[0].text)

                catalog = await call("list_algorithms")
                (item,) = catalog["algorithms"]
                verified = await call("verify_algorithm", algorithm_id=algorithm)
                denied = await session.call_tool(
                    "describe_algorithm", {"algorithm_id": "__uninstalled__"}
                )
                if (
                    catalog["schema"] != CONTRACT
                    or item["algorithm_id"] != algorithm
                    or item["paper_id"] != manifest["paper_ids"][algorithm]
                    or verified.get("algorithm_id") != algorithm
                    or verified.get("gpu_tested") is not False
                    or verified.get("status") != "verified"
                    or not failed(denied)
                ):
                    raise ValueError("KNLP algorithm isolation or verification failed")
                return dict(
                    schema=CONTRACT,
                    algorithm=algorithm,
                    tools=sorted(TOOLS),
                    gpu_tested=False,
                    stdio_verified=True,
                )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    scan_parser = commands.add_parser("scan")
    scan_parser.add_argument("queue", type=Path)
    build = commands.add_parser("stage")
    build.add_argument("paper")
    build.add_argument("destination", type=Path)
    test = commands.add_parser(
        "probe", help="Run the trusted bundle using a separate KNLP interpreter"
    )
    test.add_argument("directory", type=Path)
    test.add_argument("--python", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "scan":
        raw = args.queue.read_bytes()
        source = json.loads(raw)
        result = scan(source, index())
        result["snapshot_sha256"] = digest(raw)
        if source.get("schema_version") == 1:
            result["classification_metrics"] = source.get("metrics")
    elif args.command == "probe":
        result = asyncio.run(
            asyncio.wait_for(probe(args.directory, args.python), timeout=60)
        )
    else:
        binding = route(args.paper, "", set(), index())
        result = stage(binding, args.destination)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
