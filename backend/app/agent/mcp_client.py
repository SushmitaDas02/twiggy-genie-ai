import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

import httpx
from jsonschema import Draft202012Validator
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Tool

from app.agent.errors import MCPClientError, MCPToolError
from app.services.dietary_rules import safe_dietary_rejection


logger = logging.getLogger(__name__)


def _structured_tool_error(error_message: str) -> dict[str, Any] | None:
    json_start = error_message.find("{")
    if json_start < 0:
        return None
    try:
        parsed = json.loads(error_message[json_start:])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


ALLOWED_MCP_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "remove_from_cart",
    "set_cart_quantity",
    "view_cart",
    "preview_order",
    "confirm_checkout",
    "place_order",
    "track_order",
    "cancel_order",
    "list_orders",
}


class MCPClient:
    def __init__(
        self,
        *,
        url: str,
        bearer_token: str,
        timeout_seconds: float = 30,
        httpx_client_factory: Callable[..., httpx.AsyncClient] | None = None,
    ) -> None:
        if not bearer_token:
            raise MCPClientError("MCP bearer token is required")
        self._url = url
        self._bearer_token = bearer_token
        self._timeout_seconds = timeout_seconds
        self._httpx_client_factory = (
            httpx_client_factory or httpx.AsyncClient
        )
        self._http_client: httpx.AsyncClient | None = None
        self._transport_context = None
        self._session_context = None
        self._session: ClientSession | None = None
        self._tools: dict[str, Tool] = {}

    async def __aenter__(self) -> "MCPClient":
        try:
            self._http_client = self._httpx_client_factory(
                headers={"Authorization": f"Bearer {self._bearer_token}"},
                timeout=self._timeout_seconds,
            )
            self._transport_context = streamable_http_client(
                self._url,
                http_client=self._http_client,
            )
            read_stream, write_stream, _ = (
                await self._transport_context.__aenter__()
            )
            self._session_context = ClientSession(read_stream, write_stream)
            self._session = await self._session_context.__aenter__()
            await self._session.initialize()
            return self
        except asyncio.CancelledError:
            await self._cleanup()
            raise
        except Exception as exc:
            await self._cleanup()
            logger.warning("MCP session initialization failed")
            raise MCPClientError("MCP session initialization failed") from exc

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        await self._cleanup()

    async def _cleanup(self) -> None:
        try:
            if self._session_context is not None:
                await self._session_context.__aexit__(None, None, None)
        except (Exception, asyncio.CancelledError):
            logger.warning("MCP session cleanup failed")
        finally:
            self._session_context = None
            self._session = None
            try:
                if self._transport_context is not None:
                    await self._transport_context.__aexit__(None, None, None)
            except (Exception, asyncio.CancelledError):
                logger.warning("MCP transport cleanup failed")
            finally:
                self._transport_context = None
                if self._http_client is not None:
                    try:
                        await self._http_client.aclose()
                    except (Exception, asyncio.CancelledError):
                        logger.warning("MCP HTTP client cleanup failed")
                    finally:
                        self._http_client = None

    async def discover_tools(self) -> list[Tool]:
        if self._session is None:
            raise MCPClientError("MCP client is not connected")
        try:
            result = await self._session.list_tools()
        except Exception as exc:
            logger.warning("MCP tool discovery failed")
            raise MCPClientError("MCP tool discovery failed") from exc
        discovered = {tool.name: tool for tool in result.tools}
        unknown = set(discovered) - ALLOWED_MCP_TOOLS
        if unknown:
            raise MCPClientError(
                f"Discovered unsupported MCP tools: {sorted(unknown)}"
            )
        missing = ALLOWED_MCP_TOOLS - set(discovered)
        if missing:
            raise MCPClientError(
                f"MCP server is missing required tools: {sorted(missing)}"
            )
        self._tools = discovered
        return [discovered[name] for name in sorted(discovered)]

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        if name not in ALLOWED_MCP_TOOLS:
            raise MCPToolError(f"Unsupported MCP tool: {name}")
        tool = self._tools.get(name)
        if tool is None:
            raise MCPToolError(f"MCP tool is not discovered: {name}")
        try:
            Draft202012Validator(tool.inputSchema).validate(arguments)
        except Exception as exc:
            raise MCPToolError(f"Invalid arguments for {name}") from exc
        if self._session is None:
            raise MCPClientError("MCP client is not connected")

        try:
            result = await self._session.call_tool(name, arguments)
        except Exception as exc:
            logger.warning("MCP tool execution failed", extra={"tool": name})
            raise MCPClientError("MCP tool transport failed") from exc
        if result.isError:
            error_message = " ".join(
                item.text
                for item in result.content
                if hasattr(item, "text") and item.text
            )
            structured_error = _structured_tool_error(error_message)
            if (
                isinstance(structured_error, dict)
                and isinstance(structured_error.get("code"), str)
                and isinstance(structured_error.get("message"), str)
                and structured_error["code"]
                in {
                    "ALLERGEN_CONFLICT",
                    "DIET_CONFLICT",
                    "JAIN_COMPATIBILITY_CONFLICT",
                    "UNVERIFIED_DIETARY_CLASSIFICATION",
                    "MAX_TOTAL_EXCEEDED",
                    "HIGH_VALUE_APPROVAL_REQUIRED",
                    "STANDARD_CONFIRMATION_REQUIRED",
                }
            ):
                raise MCPToolError(
                    structured_error["message"],
                    metadata=structured_error,
                )
            dietary_rejection = safe_dietary_rejection(error_message)
            if dietary_rejection is not None:
                raise MCPToolError(dietary_rejection)
            error_text = error_message.casefold()
            safe_failures = {
                "confirmation has already been consumed": (
                    "Confirmation has already been consumed"
                ),
                "confirmation is no longer valid": (
                    "Confirmation is no longer valid"
                ),
                "confirmation has expired": "Confirmation has expired",
                "confirmation no longer matches the current checkout": (
                    "Confirmation no longer matches the current checkout"
                ),
                "confirmation not found": "Confirmation not found",
                "confirmation result is unavailable": (
                    "Confirmation has already been consumed"
                ),
            }
            for marker, message in safe_failures.items():
                if marker in error_text:
                    raise MCPToolError(message)
            raise MCPToolError("MCP tool execution failed")
        if result.structuredContent is not None:
            return result.structuredContent
        text = "\n".join(
            item.text
            for item in result.content
            if hasattr(item, "text") and item.text
        )
        if not text:
            raise MCPToolError(f"MCP tool {name} returned no result")
        return {"output": text}
