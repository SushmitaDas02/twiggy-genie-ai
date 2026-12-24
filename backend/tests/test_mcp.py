import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from fastapi import FastAPI
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.core.security import create_access_token, hash_password
from app.database import Base
import app.models  # noqa: F401
from app.models.dish import Dish
from app.models.restaurant import Restaurant
from app.models.user import User
from app.mcp_server.server import MCPMount


DATASET_DIR = Path(__file__).resolve().parents[2] / "dataset"


@pytest.fixture
def mcp_context(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "test-only-signing-secret-not-for-production")
    get_settings.cache_clear()
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(test_engine)
    test_session = sessionmaker(
        bind=test_engine,
        autoflush=False,
        expire_on_commit=False,
    )

    restaurants = json.loads(
        (DATASET_DIR / "restaurants.json").read_text(encoding="utf-8")
    )
    dishes = json.loads(
        (DATASET_DIR / "dishes.json").read_text(encoding="utf-8")
    )
    with test_session.begin() as db:
        db.add_all(
            [
                Restaurant(
                    id=item["id"],
                    name=item["name"],
                    city=item["city"],
                    cuisine=item["cuisine"],
                    description=item["description"],
                    lat=item["lat"],
                    lng=item["lng"],
                    rating=item["rating"],
                    open_hours=item["open_hours"],
                    is_open=item["is_open"],
                    price_band=item["price_band"],
                )
                for item in restaurants
            ]
        )
        db.flush()
        db.add_all(
            [
                Dish(
                    id=item["id"],
                    restaurant_id=item["restaurant_id"],
                    name=item["name"],
                    veg_type=item["veg_type"],
                    jain_friendly=item["jain_friendly"],
                    spice_level=item["spice_level"],
                    allergens=item["allergens"],
                    price=item["price"],
                    prep_minutes=item["prep_minutes"],
                    rating=item["rating"],
                )
                for item in dishes
            ]
        )

    mount = MCPMount(session_factory=test_session)
    test_app = FastAPI()
    test_app.add_route("/mcp", mount, methods=["GET", "POST", "DELETE"])
    test_app.mount("/mcp/", mount)

    yield test_session, mount, test_app

    test_engine.dispose()
    get_settings.cache_clear()


def create_user(
    test_session,
    *,
    email: str,
    active: bool = True,
) -> tuple[User, str]:
    with test_session.begin() as db:
        user = User(
            id=f"user-{email}",
            name="MCP User",
            email=email,
            password_hash=hash_password("SecurePassword123"),
            address="123 MCP Street",
            city="Bengaluru",
            diet="veg",
            allergens=[],
            default_budget=500,
            is_active=active,
        )
        db.add(user)
    return user, create_access_token(user.id)


def run_mcp(
    mount: MCPMount,
    test_app: FastAPI,
    operation,
    *,
    token: str | None = None,
    endpoint: str = "http://127.0.0.1:8000/mcp",
) -> Any:
    async def invoke() -> Any:
        headers = {"Authorization": f"Bearer {token}"} if token else {}

        async with mount.lifespan():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=test_app),
                base_url="http://127.0.0.1:8000",
                headers=headers,
            ) as http_client:
                async with streamable_http_client(
                    endpoint,
                    http_client=http_client,
                ) as (read_stream, write_stream, _):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        return await operation(session)

    return asyncio.run(invoke())


def find_http_status_error(exc: BaseException) -> httpx.HTTPStatusError | None:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc
    if isinstance(exc, BaseExceptionGroup):
        for child in exc.exceptions:
            found = find_http_status_error(child)
            if found is not None:
                return found
    return None


@pytest.mark.parametrize(
    "endpoint",
    ["http://127.0.0.1:8000/mcp", "http://127.0.0.1:8000/mcp/"],
)
def test_mcp_initialization_and_exact_tool_discovery(mcp_context, endpoint):
    _, mount, test_app = mcp_context
    _, token = create_user(
        mcp_context[0],
        email="discovery@example.com",
    )

    def operation(session: ClientSession):
        async def inspect_tools():
            result = await session.list_tools()
            search = await session.call_tool(
                "search_restaurants",
                {"city": "Bengaluru", "page_size": 1},
            )
            return [tool.name for tool in result.tools], search

        return inspect_tools()

    names, search = run_mcp(
        mount,
        test_app,
        operation,
        token=token,
        endpoint=endpoint,
    )

    assert names == ["search_restaurants", "get_menu", "add_to_cart", "view_cart"]
    assert search.isError is False
    assert search.structuredContent["items"]


@pytest.mark.parametrize("endpoint", ["http://127.0.0.1:8000/mcp", "http://127.0.0.1:8000/mcp/"])
def test_mcp_endpoint_variants_do_not_redirect(mcp_context, endpoint):
    _, mount, test_app = mcp_context

    async def request() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=test_app),
            base_url="http://127.0.0.1:8000",
            follow_redirects=False,
        ) as client:
            return await client.post(
                endpoint,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "verify", "version": "1"},
                    },
                },
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                },
            )

    async def invoke() -> httpx.Response:
        async with mount.lifespan():
            return await request()

    response = asyncio.run(invoke())
    assert response.status_code == 401
    assert response.headers.get("location") is None


@pytest.mark.parametrize(
    ("token_kind", "expected_status"),
    [
        ("missing", 401),
        ("malformed", 401),
        ("invalid-signature", 401),
        ("expired", 401),
        ("inactive", 401),
    ],
)
def test_mcp_authentication_failures(
    mcp_context,
    token_kind: str,
    expected_status: int,
):
    test_session, mount, test_app = mcp_context
    token = None
    if token_kind == "malformed":
        token = "not-a-jwt"
    elif token_kind == "invalid-signature":
        user, _ = create_user(test_session, email="invalid@example.com")
        now = datetime.now(UTC)
        token = jwt.encode(
            {
                "sub": user.id,
                "iat": now,
                "exp": now + timedelta(minutes=5),
                "type": "access",
            },
            "wrong-signing-secret-for-verification",
            algorithm="HS256",
        )
    elif token_kind == "expired":
        user, _ = create_user(test_session, email="expired@example.com")
        token = create_access_token(
            user.id,
            expires_delta=timedelta(seconds=-1),
        )
    elif token_kind == "inactive":
        _, token = create_user(
            test_session,
            email="inactive@example.com",
            active=False,
        )

    async def operation(session: ClientSession):
        await session.list_tools()

    with pytest.raises(BaseExceptionGroup) as error:
        run_mcp(mount, test_app, operation, token=token)

    status_error = find_http_status_error(error.value)
    assert status_error is not None
    assert status_error.response.status_code == expected_status


def test_mcp_discovery_and_cart_tools(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="tools@example.com")

    async def operation(session: ClientSession):
        search = await session.call_tool(
            "search_restaurants",
            {"city": "Bengaluru", "cuisine": "South Indian", "page_size": 5},
        )
        menu = await session.call_tool(
            "get_menu",
            {"restaurant_id": "R001", "veg_type": "veg", "page_size": 5},
        )
        added = await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 2},
        )
        cart = await session.call_tool("view_cart", {})
        return search, menu, added, cart

    search, menu, added, cart = run_mcp(
        mount,
        test_app,
        operation,
        token=token,
    )

    assert search.isError is False
    assert search.structuredContent["items"]
    assert all(item["city"] == "Bengaluru" for item in search.structuredContent["items"])
    assert menu.structuredContent["items"]
    assert all(item["restaurant_id"] == "R001" for item in menu.structuredContent["items"])
    assert added.structuredContent["subtotal"] == 686
    assert cart.structuredContent["items"][0]["quantity"] == 2
    assert cart.structuredContent["subtotal"] == 686


def test_mcp_cart_ownership_isolation(mcp_context):
    test_session, mount, test_app = mcp_context
    _, first_token = create_user(test_session, email="first@example.com")
    _, second_token = create_user(test_session, email="second@example.com")

    async def add(session: ClientSession):
        return await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
        )

    run_mcp(mount, test_app, add, token=first_token)

    async def view(session: ClientSession):
        return await session.call_tool("view_cart", {})

    second_cart = run_mcp(mount, test_app, view, token=second_token)
    assert second_cart.structuredContent["items"] == []


def test_mcp_concurrent_users_have_isolated_auth_and_cart(mcp_context):
    test_session, mount, test_app = mcp_context
    _, first_token = create_user(test_session, email="concurrent-first@example.com")
    _, second_token = create_user(test_session, email="concurrent-second@example.com")

    async def concurrent_operations() -> tuple[Any, Any]:
        async with mount.lifespan():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=test_app),
                base_url="http://127.0.0.1:8000",
                headers={"Authorization": f"Bearer {first_token}"},
            ) as first_http:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=test_app),
                    base_url="http://127.0.0.1:8000",
                    headers={"Authorization": f"Bearer {second_token}"},
                ) as second_http:
                    async with streamable_http_client(
                        "http://127.0.0.1:8000/mcp",
                        http_client=first_http,
                    ) as (first_read, first_write, _):
                        async with streamable_http_client(
                            "http://127.0.0.1:8000/mcp",
                            http_client=second_http,
                        ) as (second_read, second_write, _):
                            async with ClientSession(first_read, first_write) as first:
                                async with ClientSession(second_read, second_write) as second:
                                    await asyncio.gather(
                                        first.initialize(),
                                        second.initialize(),
                                    )
                                    first_added, second_added = await asyncio.gather(
                                        first.call_tool(
                                            "add_to_cart",
                                            {"dish_id": "D0001", "quantity": 1},
                                        ),
                                        second.call_tool(
                                            "add_to_cart",
                                            {"dish_id": "D0026", "quantity": 2},
                                        ),
                                    )
                                    first_cart, second_cart = await asyncio.gather(
                                        first.call_tool("view_cart", {}),
                                        second.call_tool("view_cart", {}),
                                    )
                                    return (
                                        (first_added, first_cart),
                                        (second_added, second_cart),
                                    )

    (first_added, first_cart), (second_added, second_cart) = asyncio.run(
        concurrent_operations()
    )

    assert first_added.isError is False
    assert second_added.isError is False
    assert first_cart.structuredContent["items"][0]["dish_id"] == "D0001"
    assert first_cart.structuredContent["items"][0]["quantity"] == 1
    assert second_cart.structuredContent["items"][0]["dish_id"] == "D0026"
    assert second_cart.structuredContent["items"][0]["quantity"] == 2


def test_mcp_invalid_dish_quantity_and_mixed_restaurant(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="errors@example.com")

    async def operation(session: ClientSession):
        invalid_dish = await session.call_tool(
            "add_to_cart",
            {"dish_id": "D9999", "quantity": 1},
        )
        invalid_quantity = await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 0},
        )
        unavailable_dish = await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0301", "quantity": 1},
        )
        unknown_argument = await session.call_tool(
            "search_restaurants",
            {"city": "Bengaluru", "user_id": "other"},
        )
        await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
        )
        mixed = await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0026", "quantity": 1},
        )
        return invalid_dish, invalid_quantity, unavailable_dish, unknown_argument, mixed

    invalid_dish, invalid_quantity, unavailable_dish, unknown_argument, mixed = run_mcp(
        mount,
        test_app,
        operation,
        token=token,
    )

    assert invalid_dish.isError is True
    assert invalid_quantity.isError is True
    assert unavailable_dish.isError is True
    assert unknown_argument.isError is True
    assert mixed.isError is True
