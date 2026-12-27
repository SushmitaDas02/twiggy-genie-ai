from __future__ import annotations

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Tool


ALLOWED_MCP_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "update_cart_item",
    "remove_cart_item",
    "clear_cart",
    "view_cart",
    "preview_order",
    "stage_order_preview",
    "acknowledge_high_value_order",
    "place_order",
    "track_order",
    "cancel_order",
    "list_orders",
    "get_usual_orders",
}


def _tool_error_message(name: str, content: list) -> str:
    text = "\n".join(
        item.text
        for item in content
        if getattr(item, "text", None)
    ).strip()
    prefix = f"Error executing tool {name}:"
    if text.startswith(prefix):
        text = text[len(prefix):].strip()
    return text or "MCP tool call failed"


class MCPToolClient:
    def __init__(self, mcp_url: str):
        self.mcp_url = mcp_url

    async def discover_tools(self, bearer_token: str) -> list[Tool]:
        async with httpx.AsyncClient(
            headers={"Authorization": f"Bearer {bearer_token}"},
            timeout=httpx.Timeout(30.0, read=60.0),
        ) as http_client:
            async with streamable_http_client(
                self.mcp_url,
                http_client=http_client,
            ) as (read_stream, write_stream, _):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.list_tools()
                    return [
                        tool
                        for tool in result.tools
                        if tool.name in ALLOWED_MCP_TOOLS
                    ]

    async def call_tool(
        self,
        bearer_token: str,
        name: str,
        arguments: dict,
    ) -> dict:
        if name not in ALLOWED_MCP_TOOLS:
            raise ValueError("Tool execution is not allowed")
        tool_error = None
        async with httpx.AsyncClient(
            headers={"Authorization": f"Bearer {bearer_token}"},
            timeout=httpx.Timeout(30.0, read=60.0),
        ) as http_client:
            async with streamable_http_client(
                self.mcp_url,
                http_client=http_client,
            ) as (read_stream, write_stream, _):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.call_tool(name, arguments)
                    if result.isError:
                        error_message = _tool_error_message(name, result.content)
                        if name in {"preview_order", "stage_order_preview"}:
                            return {"error": error_message}
                        tool_error = error_message
                    elif result.structuredContent is not None:
                        return result.structuredContent
                    else:
                        text = "\n".join(
                            item.text
                            for item in result.content
                            if getattr(item, "text", None)
                        )
                        if text:
                            import json

                            try:
                                return json.loads(text)
                            except json.JSONDecodeError:
                                return {"text": text}
        if tool_error is not None:
            raise RuntimeError(tool_error)
        return {}
