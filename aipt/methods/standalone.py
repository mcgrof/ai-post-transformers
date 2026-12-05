"""Serve the verified LoRA operation with paper metadata over MCP stdio."""

import asyncio
import json

from .linear_forward import loralib_linear_forward
from .schema import LORA_TOOL


def main():
    from jsonschema import ValidationError, validate
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp.types import (CallToolResult, ListResourcesResult, ListToolsResult,
                           ReadResourceResult, Resource, TextContent,
                           TextResourceContents, Tool)

    async def tools(ctx, params):
        return ListToolsResult(tools=[Tool(**LORA_TOOL)])

    async def call(ctx, params):
        try:
            if params.name != LORA_TOOL["name"]:
                raise ValueError("Unknown method")
            args = params.arguments or {}
            validate(args, LORA_TOOL["input_schema"])
            result = loralib_linear_forward(**args)
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(result, allow_nan=False))],
                                  structured_content=result)
        except (ValueError, TypeError, RuntimeError, ValidationError) as exc:
            return CallToolResult(content=[TextContent(type="text", text=str(exc))], is_error=True)

    async def resources(ctx, params):
        return ListResourcesResult(resources=[Resource(uri="paper://arxiv/2106.09685",
            name="LoRA paper and validation scope", mime_type="application/json")])

    async def read(ctx, params):
        if str(params.uri) != "paper://arxiv/2106.09685":
            raise ValueError("Unknown paper resource")
        metadata = {"title": "LoRA: Low-Rank Adaptation of Large Language Models",
                    "url": "https://arxiv.org/abs/2106.09685", "code": "https://github.com/microsoft/LoRA",
                    "capability": "verified_method", "limits": "CPU float64 linear-layer forward only; no training, checkpoints or paper benchmark reproduction."}
        return ReadResourceResult(contents=[TextResourceContents(uri=params.uri,
            mime_type="application/json", text=json.dumps(metadata))])

    server = Server("LoRA linear adapter", version="1.0.0", on_list_tools=tools,
                    on_call_tool=call, on_list_resources=resources, on_read_resource=read)

    async def run():
        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())

    asyncio.run(run())


if __name__ == "__main__":
    main()
