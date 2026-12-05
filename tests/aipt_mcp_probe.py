"""Run SDK integration checks without changing the podcast's dependencies."""

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx2 as httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from aipt.store import Corpus
from aipt.releases import validate_release


async def probe(config):
    c = Corpus(config["state"])
    expected = c.search("calibration")["results"]
    command = ["-m", "aipt", "--state-dir", config["state"]]
    cli = subprocess.run(
        [sys.executable, *command, "search", "calibration", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(cli.stdout)["results"] == expected
    params = StdioServerParameters(
        command=sys.executable,
        args=command + ["mcp", "serve"],
        env={"PYTHONPATH": os.environ["PYTHONPATH"]},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            assert {t.name for t in tools.tools} == {
                "aipt_search",
                "aipt_read",
                "aipt_grep",
                "aipt_paper",
                "aipt_status",
                "aipt_mcp_list",
                "aipt_results",
            }
            result = await session.call_tool(
                "aipt_search", {"query": "calibration"}
            )
            assert json.loads(result.content[0].text)["results"] == expected
            denied = await session.call_tool(
                "aipt_read", {"document_id": config["secret"]}
            )
            assert denied.is_error
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    service = subprocess.Popen(
        [sys.executable, *command, "serve", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        async with httpx.AsyncClient() as client:
            for _ in range(100):
                try:
                    r = await client.get(base + "/health")
                    if r.status_code == 200:
                        break
                except httpx.ConnectError:
                    pass
                await asyncio.sleep(0.05)
            else:
                raise RuntimeError("HTTP server did not become ready")
            r = await client.get(
                base + "/aipt/api/search", params={"query": "calibration"}
            )
            assert r.status_code == 200 and r.json()["results"] == expected
            assert (
                await client.get(
                    base + "/health",
                    headers={"Origin": "https://evil.example"},
                )
            ).status_code == 403
            assert (
                await client.get(
                    base + "/health", headers={"Host": "evil.example"}
                )
            ).status_code == 403
            assert (
                await client.get(
                    base + "/aipt/api/search",
                    params={
                        "query": "calibration",
                        "owner": "other@example.org",
                    },
                )
            ).status_code == 400

        async def scoped(index):
            release = config["releases"][index]
            endpoint = (
                base
                + "/papers/"
                + release["paper_key"]
                + "/"
                + release["release_id"]
                + "/mcp"
            )
            async with streamable_http_client(endpoint) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(
                        "aipt_search", {"query": "calibration"}
                    )
                    hits = json.loads(result.content[0].text)["results"]
                    assert hits and all(
                        h["paper_keys"] == [release["paper_key"]] for h in hits
                    )
                    denied = await session.call_tool(
                        "aipt_read",
                        {"document_id": config["documents"][1 - index]},
                    )
                    assert denied.is_error
                    resources = await session.list_resources()
                    contents = await session.read_resource(
                        resources.resources[0].uri
                    )
                    assert (
                        json.loads(contents.contents[0].text)["paper"]["key"]
                        == release["paper_key"]
                    )
            evidence = await validate_release(
                c,
                release["paper_key"],
                release["release_id"],
                endpoint=endpoint,
            )
            assert evidence["success"], evidence
            assert (
                c.mcp_list(paper=release["paper_key"])["releases"][0]["status"]
                == "package_ready"
            )

        await asyncio.gather(scoped(0), scoped(1))
    finally:
        service.terminate()
        try:
            service.wait(timeout=5)
        except subprocess.TimeoutExpired:
            service.kill()
        stderr = service.stderr.read().decode()
        service.stderr.close()
        if service.returncode not in (0, -15):
            print(stderr, file=sys.stderr)
    return {"success": True, "transports": ["stdio", "streamable-http"]}


if __name__ == "__main__":
    print(
        json.dumps(
            asyncio.run(probe(json.loads(Path(sys.argv[1]).read_text())))
        )
    )
