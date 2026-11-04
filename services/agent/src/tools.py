"""The MCP server's tools, handed to Claude. Owner: Moksha.

    async with McpTools.connect() as tools:
        tools.definitions()                       # what Claude sees: each tool's name, description and parameters
        await tools.call("search_paintings", {...})  # -> content blocks for a tool_result, and whether it failed

The tools themselves live in the MCP server (services/mcp); this file only connects to it (MCP_URL) and translates
between MCP's message format and Claude's. Each lens opens its own connection.
"""

import os
from contextlib import asynccontextmanager

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

MCP_URL = os.environ.get("MCP_URL", "http://mcp:8000/mcp")


class McpTools:
    def __init__(self, session: ClientSession, tools: list):
        self.session = session
        self.tools = tools

    @classmethod
    @asynccontextmanager
    async def connect(cls, url: str = MCP_URL):
        async with streamable_http_client(url) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield cls(session, (await session.list_tools()).tools)

    def definitions(self) -> list[dict]:
        return [{"name": t.name, "description": t.description or "", "input_schema": t.inputSchema} for t in self.tools]

    async def call(self, name: str, arguments: dict) -> tuple[list[dict], bool]:
        result = await self.session.call_tool(name, arguments)
        return [_to_claude(c) for c in result.content], bool(result.isError)


def _to_claude(content) -> dict:
    """One MCP content item as a Claude content block (text, or an image Claude can look at)."""
    if content.type == "image":
        return {"type": "image", "source": {"type": "base64", "media_type": content.mimeType, "data": content.data}}
    return {"type": "text", "text": getattr(content, "text", str(content))}
