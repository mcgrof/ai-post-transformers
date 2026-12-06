"""Build immutable paper connectors and promote only checked HTTP releases."""

import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
import os
import sys
import time
import zipfile
from pathlib import Path

from .store import CorpusError, digest, encoded

PUBLIC_ORIGIN = "https://podcast.do-not-panic.com"
CONVERTER_COMMIT = "8c2d059165ef8cdcb70dbea76655b9c2b55b38e6"
STATES = {
    "candidate",
    "building",
    "blocked",
    "package_ready",
    "live",
    "degraded",
    "retired",
    "published",
}
CONNECTOR = '''"""Stdio connector for the immutable paper endpoint in manifest.json."""
import asyncio
import json
from pathlib import Path
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server import Server
from mcp.server.stdio import stdio_server

async def main():
    manifest = json.loads(Path(__file__).with_name("manifest.json").read_text())
    async with streamable_http_client(manifest["endpoint"]) as (read, write):
        async with ClientSession(read, write) as remote:
            await remote.initialize()
            async def tools(ctx, params):
                return await remote.list_tools()
            async def call(ctx, params):
                return await remote.call_tool(params.name, params.arguments or {})
            async def resources(ctx, params):
                return await remote.list_resources()
            async def read_resource(ctx, params):
                return await remote.read_resource(params.uri)
            server = Server(manifest["paper_key"], on_list_tools=tools,
                            on_call_tool=call, on_list_resources=resources,
                            on_read_resource=read_resource)
            async with stdio_server() as (reader, writer):
                await server.run(reader, writer, server.create_initialization_options())

if __name__ == "__main__":
    asyncio.run(main())
'''


def save_release(corpus, release_id, paper_key, status, capability, manifest):
    if status not in STATES:
        raise ValueError("Unknown release state")
    with corpus.connection() as c:
        c.execute(
            "INSERT OR REPLACE INTO releases VALUES (?,?,?,?,?)",
            (release_id, paper_key, status, capability, encoded(manifest)),
        )
        corpus._bump(c)


def build_knowledge(corpus, identity):
    info = corpus.paper(identity)
    key = info["paper"]["key"]
    if info["paper"]["title"].startswith("arXiv ") or info["paper"][
        "title"
    ] == info["paper"].get("source_url"):
        return {
            "paper_key": key,
            "status": "blocked",
            "reason": "Paper metadata is not verified; published mentions remain searchable",
        }
    documents = [
        d for d in info["documents"] if d["active"] and d["outcome"] == "ok"
    ]
    documents.sort(key=lambda d: d["id"])
    info["episodes"].sort(key=lambda e: e["key"])
    if not documents:
        return {
            "paper_key": key,
            "status": "blocked",
            "reason": "No eligible retained public artifact",
        }
    snapshot = {
        "builder": "aipt-native-1",
        "paper": info["paper"],
        "documents": documents,
        "episodes": info["episodes"],
        "connector": digest(CONNECTOR),
        "schema_version": 1,
    }
    release_id = "knowledge-" + digest(encoded(snapshot))[:16]
    existing = next(
        (
            r
            for r in corpus.mcp_list(paper=key)["releases"]
            if r["release_id"] == release_id
        ),
        None,
    )
    if existing:
        return existing
    endpoint = f"{PUBLIC_ORIGIN}/papers/{key}/{release_id}/mcp"
    manifest = dict(
        title=info["paper"]["title"],
        endpoint=endpoint,
        transport="streamable-http",
        auth="public_read_only",
        source_url=info["paper"].get("source_url"),
        source_versions=[
            {k: d[k] for k in ("id", "kind", "version", "sha256", "rights")}
            for d in documents
        ],
        capability="knowledge_only",
        converter_commit=None,
        converter="AIPT retained-evidence connector v1",
        limitations="Search and read eligible retained evidence. Generated discussion is labeled. This release does not execute the paper's method.",
        last_successful_check=None,
        paper_snapshot=info["paper"],
        episode_snapshot=info["episodes"],
    )
    folder = corpus.directory / "packages"
    folder.mkdir(exist_ok=True)
    archive = folder / f"{key}-{release_id}.zip"
    packaged = dict(manifest, paper_key=key, release_id=release_id)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        contents = {
            "server.py": CONNECTOR,
            "manifest.json": encoded(packaged),
            "requirements.txt": "mcp==2.3.0\n",
            "USAGE.md": "# Paper evidence connector\n\nInstall requirements.txt in a Python environment, then run `python server.py`.\nThis stdio connector needs network access to the public endpoint in manifest.json.\nIt searches retained evidence and does not reproduce or train the paper's model.\n",
        }
        for name, content in sorted(contents.items()):
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.external_attr = 0o100644 << 16
            z.writestr(entry, content)
    manifest.update(
        package_sha256=digest(archive.read_bytes()),
        package_url=f"{PUBLIC_ORIGIN}/aipt/packages/{archive.name}",
        package_file=archive.name,
    )
    save_release(
        corpus, release_id, key, "package_ready", "knowledge_only", manifest
    )
    return dict(
        manifest, release_id=release_id, paper_key=key, status="package_ready"
    )


def register_lora(corpus, project):
    """Admit the one independently verified conversion, never arbitrary code."""
    from .methods.schema import LORA_TOOL

    project = Path(project)
    receipt = json.loads(
        (project / "reports/delivery-validation.json").read_text()
    )
    workflow = json.loads(
        (project / "reports/workflow-complete.json").read_text()
    )
    if not receipt.get("success") or not workflow.get("success"):
        raise CorpusError(
            "verification_required", "Conversion gates did not pass"
        )
    archive = project / "dist/LoRA-mcp.zip"
    sha = digest(archive.read_bytes())
    from .methods import linear_forward

    wrapper = digest(Path(linear_forward.__file__).read_bytes())
    if (
        sha != receipt["archive_sha256"]
        or wrapper != receipt["execution"]["wrapper_sha256"]
    ):
        raise CorpusError("verification_required", "Verified artifact changed")
    knowledge = build_knowledge(corpus, "arxiv-2106.09685")
    if "release_id" not in knowledge:
        raise CorpusError(
            "source_unavailable", "Public LoRA evidence is required"
        )
    cases = json.loads(
        (project / "reports/mcp-acceptance-cases.json").read_text()
    )
    release_id = "method-" + sha[:16]
    file = corpus.directory / "packages" / ("lora-" + release_id + ".zip")
    file.write_bytes(archive.read_bytes())
    excluded = {
        "release_id",
        "paper_key",
        "status",
        "validation",
        "last_failed_check",
    }
    manifest = {k: v for k, v in knowledge.items() if k not in excluded}
    manifest.update(
        endpoint=None,
        transport="stdio",
        auth="local_process",
        capability="verified_operation",
        converter="Paper2Agent/Paper2MCP",
        converter_commit=CONVERTER_COMMIT,
        code_repository="https://github.com/microsoft/LoRA",
        code_commit="c4593f060e6a368d7bb5af5273b8e42810cdef90",
        tools=[LORA_TOOL],
        method_validation={
            "success": True,
            "archive_sha256": sha,
            "wrapper_sha256": wrapper,
            "receipt_sha256": digest(encoded(receipt)),
            "independent_checks": len(
                receipt["execution"]["independent_outcomes"]
            ),
        },
        validation_case=cases[0],
        limitations="Verified bounded CPU float64 LoRA linear forward operation, dimensions and rank 1–32. No training, checkpoints or paper benchmark reproduction. Standalone package tested on Linux x86_64, CPython 3.13.15.",
        package_sha256=sha,
        package_file=file.name,
        package_url=f"{PUBLIC_ORIGIN}/aipt/packages/{file.name}",
        last_successful_check=None,
    )
    save_release(
        corpus,
        release_id,
        "arxiv-2106.09685",
        "package_ready",
        "verified_operation",
        manifest,
    )
    return dict(
        manifest,
        release_id=release_id,
        paper_key="arxiv-2106.09685",
        status="package_ready",
    )


def check_package(release):
    import requests

    with requests.get(
        release["package_url"], timeout=(10, 30), stream=True
    ) as response:
        response.raise_for_status()
        content = bytearray()
        for block in response.iter_content(65536):
            content.extend(block)
            if len(content) > 5_000_000:
                raise ValueError("Package exceeds the download limit")
    if digest(content) != release["package_sha256"]:
        raise ValueError(
            "Public package hash differs from the validated archive"
        )


def reference_matches(actual, expected):
    """Compare complete numeric outputs and the saved provenance fields."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and reference_matches(actual[key], value)
            for key, value in expected.items()
        )
    return actual == expected


async def validate_release(corpus, paper_key, release_id, *, endpoint=None):
    """Exercise real transport calls before recording a release as live."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    release = next(
        (
            r
            for r in corpus.mcp_list(paper=paper_key)["releases"]
            if r["release_id"] == release_id
        ),
        None,
    )
    if not release:
        raise CorpusError("release_unavailable", "Unknown release")
    target = endpoint or release["endpoint"]
    evidence = {
        "endpoint": target,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    try:
        public = target == release["endpoint"] and target.startswith(
            PUBLIC_ORIGIN + "/papers/"
        )
        if public:
            await asyncio.to_thread(check_package, release)
            evidence["package_sha256"] = release["package_sha256"]
        async with streamable_http_client(target) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                resources = await session.list_resources()
                if not tools.tools or not resources.resources:
                    raise ValueError(
                        "Tools and paper resources must both be discoverable"
                    )
                info = await session.call_tool(
                    "aipt_paper", {"identity": paper_key}
                )
                resource = await session.read_resource(
                    resources.resources[0].uri
                )
                if info.is_error or not resource.contents:
                    raise ValueError("Paper info or resource read failed")
                parsed = json.loads(info.content[0].text)
                if parsed["paper"]["key"] != paper_key:
                    raise ValueError("Endpoint returned another paper")
                document = next(
                    (d for d in parsed["documents"] if d["outcome"] == "ok"),
                    None,
                )
                if document is None:
                    raise ValueError("No readable retained public document")
                passage = await session.call_tool(
                    "aipt_read", {"document_id": document["id"], "limit": 1600}
                )
                if passage.is_error or not json.loads(
                    passage.content[0].text
                ).get("results"):
                    raise ValueError("Retained passage read failed")
                if release["capability"] != "knowledge_only":
                    case = release["validation_case"]
                    result = await session.call_tool(
                        case["tool"], case["arguments"]
                    )
                    actual = json.loads(result.content[0].text)
                    if result.is_error or not reference_matches(
                        actual, case["expected_subset"]
                    ):
                        raise ValueError(
                            "Scientific operation differs from the saved native reference"
                        )
                    evidence["method_call"] = case["name"]
                evidence.update(
                    success=True,
                    initialized=True,
                    resources_read=True,
                    tools=[t.name for t in tools.tools],
                    passage_read=True,
                )
        # Local tests validate transport but cannot certify a public deployment.
        live = public
        if live:
            manifest = {
                k: v
                for k, v in release.items()
                if k not in ("release_id", "paper_key", "status", "capability")
            }
            manifest.update(
                last_successful_check=evidence["checked_at"],
                validation=evidence,
            )
            save_release(
                corpus,
                release_id,
                paper_key,
                "live",
                release["capability"],
                manifest,
            )
    except Exception as exc:
        evidence.update(success=False, error=type(exc).__name__)
        manifest = {
            k: v
            for k, v in release.items()
            if k not in ("release_id", "paper_key", "status", "capability")
        }
        manifest["last_failed_check"] = evidence
        save_release(
            corpus,
            release_id,
            paper_key,
            "degraded" if release["status"] == "live" else "blocked",
            release["capability"],
            manifest,
        )
    return evidence


def method_tools(corpus, paper, release_id):
    from mcp.types import Tool, ToolAnnotations

    if not release_id:
        return []
    release = next(
        (
            r
            for r in corpus.mcp_list(paper=paper)["releases"]
            if r["release_id"] == release_id
        ),
        None,
    )
    if (
        not release
        or release["capability"] == "knowledge_only"
        or not release.get("method_validation", {}).get("success")
    ):
        return []
    return [
        Tool(
            name=t["name"],
            description=t["description"],
            input_schema=t["input_schema"],
            annotations=ToolAnnotations(
                read_only_hint=True,
                destructive_hint=False,
                open_world_hint=False,
            ),
        )
        for t in release.get("tools", [])
    ]


METHOD_LIMIT = asyncio.Semaphore(1)


@asynccontextmanager
async def method_slot():
    try:
        await asyncio.wait_for(METHOD_LIMIT.acquire(), timeout=1)
    except TimeoutError as exc:
        raise CorpusError(
            "method_busy", "The bounded method runner is busy"
        ) from exc
    try:
        yield
    finally:
        METHOD_LIMIT.release()


async def run_method(corpus, paper, release_id, tool_name, arguments):
    from jsonschema import validate, ValidationError

    tools = method_tools(corpus, paper, release_id)
    tool = next((t for t in tools if t.name == tool_name), None)
    if tool is None:
        raise CorpusError(
            "unknown_tool", "This release has no verified tool by that name"
        )
    if tool_name != "loralib_linear_forward" or paper != "arxiv-2106.09685":
        raise CorpusError(
            "method_unavailable",
            "No isolated runner is configured for this operation",
        )
    try:
        validate(arguments, tool.input_schema)
    except ValidationError as exc:
        raise CorpusError("invalid_arguments", exc.message) from exc
    if len(encoded(arguments)) > 60000:
        raise CorpusError(
            "invalid_arguments",
            "Method input exceeds the bounded request size",
        )
    python = os.environ.get("AIPT_METHOD_PYTHON")
    if not python:
        raise CorpusError(
            "method_unavailable",
            "The configured method runtime is unavailable",
        )
    from .config import PROJECT_ROOT

    async with method_slot():
        process = await asyncio.create_subprocess_exec(
            python,
            "-m",
            "aipt.method_runner",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=PROJECT_ROOT,
            env={
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "PYTHONPATH": str(PROJECT_ROOT),
                "CUDA_VISIBLE_DEVICES": "",
                "OMP_NUM_THREADS": "1",
                "MKL_NUM_THREADS": "1",
            },
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(encoded(arguments).encode()), timeout=15
            )
        except (TimeoutError, asyncio.CancelledError) as exc:
            process.kill()
            await process.wait()
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise CorpusError(
                "method_timeout",
                "Method call cancelled or exceeded its runtime limit",
            )
        if process.returncode or len(stdout) > 65536:
            raise CorpusError(
                "method_failed", "The bounded scientific operation failed"
            )
        result = json.loads(stdout)
        if result.get("errors"):
            raise CorpusError(
                "invalid_arguments", result["errors"][0]["message"]
            )
        return result
