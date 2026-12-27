import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

import app.agent.mcp_client as mcp_client


class ErrorSession:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def initialize(self):
        return None

    async def call_tool(self, name, arguments):
        return SimpleNamespace(
            isError=True,
            content=[
                SimpleNamespace(
                    text=f"Error executing tool {name}: Cart is empty"
                )
            ],
            structuredContent=None,
        )


def test_tool_errors_are_returned_as_clean_results(monkeypatch):
    @asynccontextmanager
    async def fake_streamable_http_client(*_args, **_kwargs):
        yield None, None, None

    monkeypatch.setattr(
        mcp_client, "streamable_http_client", fake_streamable_http_client
    )
    monkeypatch.setattr(
        mcp_client, "ClientSession", lambda *_args: ErrorSession()
    )

    result = asyncio.run(
        mcp_client.MCPToolClient("http://mcp.test").call_tool(
            bearer_token="test-token",
            name="preview_order",
            arguments={},
        )
    )

    assert result == {"error": "Cart is empty"}


def test_non_preview_tool_errors_remain_exceptions(monkeypatch):
    @asynccontextmanager
    async def fake_streamable_http_client(*_args, **_kwargs):
        try:
            yield None, None, None
        except Exception as error:
            raise ExceptionGroup("MCP task group failed", [error]) from error

    monkeypatch.setattr(
        mcp_client, "streamable_http_client", fake_streamable_http_client
    )
    monkeypatch.setattr(
        mcp_client, "ClientSession", lambda *_args: ErrorSession()
    )

    with pytest.raises(RuntimeError, match="Cart is empty"):
        asyncio.run(
            mcp_client.MCPToolClient("http://mcp.test").call_tool(
                bearer_token="test-token",
                name="place_order",
                arguments={},
            )
        )
