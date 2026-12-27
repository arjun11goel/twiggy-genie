"""Genie's connection to the Twiggy MCP server. Same endpoint and auth as any outside client."""

import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from ..config import get_settings


@dataclass
class ToolResult:
    ok: bool
    data: dict[str, Any]

    @property
    def error(self) -> dict[str, Any]:
        return self.data.get("error", {}) if not self.ok else {}


class TwiggyTools:
    def __init__(self, client: Client):
        self._client = client

    async def specs(self) -> list[dict[str, Any]]:
        """Tool definitions in the chat-completions format."""
        listed = await self._client.list_tools()
        return [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": _plain_schema(t.input_schema),
                },
            }
            for t in listed.tools
        ]

    async def call(self, name: str, args: dict[str, Any]) -> ToolResult:
        result = await self._client.call_tool(name, args)
        if not result.is_error:
            return ToolResult(True, result.structured_content or {})
        text = result.content[0].text if result.content else ""
        try:
            data = json.loads(text)
        except ValueError:
            data = {"error": {"code": "INVALID_ARGUMENTS", "message": text[:400], "details": {}}}
        return ToolResult(False, data)


def _plain_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Reduce JSON Schema to the subset that every provider accepts: no unions with null, titles or defaults."""
    properties = {}
    for name, prop in schema.get("properties", {}).items():
        variants = [v for v in prop.get("anyOf", []) if v.get("type") != "null"]
        merged = {**prop, **(variants[0] if variants else {})}
        properties[name] = {k: merged[k] for k in ("type", "description", "enum", "items") if k in merged}
    return {"type": "object", "properties": properties, "required": schema.get("required", [])}


@asynccontextmanager
async def twiggy_tools(token: str):
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30, trust_env=False) as http:
        async with Client(streamable_http_client(get_settings().mcp_url, http_client=http)) as client:
            yield TwiggyTools(client)
