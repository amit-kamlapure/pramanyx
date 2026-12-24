"""Stateless Streamable HTTP for a single, already granted Marketplace projection."""
from __future__ import annotations

from fastapi import Request, Response
from starlette.concurrency import run_in_threadpool


def transport(request: Request, raw: bytes, tool_name: str, read):
    from mcp import types
    from mcp.server.lowlevel import Server
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

    server = Server("pramanyx-mirror")

    @server.list_tools()
    async def tools():
        return [types.Tool(
            name=tool_name,
            description="Read one approved field from the last local sync. No remote refresh.",
            inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
            annotations=types.ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
        )]

    @server.call_tool()
    async def call(name, arguments):
        if name != tool_name or arguments:
            raise ValueError("Unknown tool or arguments.")
        try:
            return await run_in_threadpool(read)
        except Exception:
            # The SDK sends exception text to clients. Never include SQL or provider details.
            raise ValueError("Read withheld. Check grants, mapping and sync status.") from None

    manager = StreamableHTTPSessionManager(server, stateless=True, json_response=True)

    class Exchange(Response):
        async def __call__(self, scope, receive, send):
            # The API has already consumed the body for authorization and size checks.
            async def body():
                return {"type": "http.request", "body": raw, "more_body": False}

            async def reply(message):
                if message["type"] == "http.response.start":
                    message["headers"] = [*message.get("headers", []), (b"cache-control", b"no-store")]
                await send(message)

            async with manager.run():
                await manager.handle_request(request.scope, body, reply)

    return Exchange()
