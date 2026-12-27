import asyncio
import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.core.security import create_access_token, hash_password
from app.database import Base
import app.models  # noqa: F401
from app.models.dish import Dish
from app.models.confirmation import CheckoutConfirmation
from app.models.conversation import Conversation, PendingCheckout
from app.models.order import Order
from app.models.restaurant import Restaurant
from app.models.user import User
from app.mcp_server.server import MCPMount
from app.schemas.commerce import OrderStatus
from app.services.errors import CommerceError
from app.services.confirmation_service import hash_confirmation_id
from app.agent.pending import PendingCheckoutEncryption, PendingCheckoutStore
from app.services.cart_service import clear_cart, remove_cart_item
from app.services.checkout_invalidation import invalidate_agent_pending_checkouts
from app.services.order_service import transition_order_status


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
    diet: str = "veg",
) -> tuple[User, str]:
    with test_session.begin() as db:
        user = User(
            id=f"user-{email}",
            name="MCP User",
            email=email,
            password_hash=hash_password("SecurePassword123"),
            address="123 MCP Street",
            city="Bengaluru",
            diet=diet,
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


def preview_cart(
    mount: MCPMount,
    test_app: FastAPI,
    token: str,
    *,
    dish_id: str = "D0001",
    quantity: int = 1,
    confirm_standard: bool = True,
):
    async def operation(session: ClientSession):
        added = await session.call_tool(
            "add_to_cart",
            {"dish_id": dish_id, "quantity": quantity},
        )
        preview = await session.call_tool("preview_order", {})
        standard = None
        if confirm_standard:
            standard = await session.call_tool(
                "confirm_checkout",
                {
                    "confirmation_id": preview.structuredContent[
                        "confirmation_id"
                    ],
                    "approval_type": "standard",
                    "confirmed": True,
                },
            )
        return added, preview, standard

    return run_mcp(mount, test_app, operation, token=token)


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

    assert names == [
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
    ]
    assert search.isError is False
    assert search.structuredContent["items"]


def test_mcp_get_menu_filters_with_authenticated_diet_profile(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="filtered-menu@example.com")

    async def operation(session: ClientSession):
        visible = await session.call_tool(
            "get_menu",
            {"restaurant_id": "R001", "page_size": 100},
        )
        explicitly_nonveg = await session.call_tool(
            "get_menu",
            {
                "restaurant_id": "R001",
                "veg_type": "nonveg",
                "page_size": 100,
            },
        )
        return visible, explicitly_nonveg

    visible, explicitly_nonveg = run_mcp(
        mount,
        test_app,
        operation,
        token=token,
    )

    assert visible.isError is False
    assert visible.structuredContent["items"]
    assert all(
        item["veg_type"] == "veg"
        for item in visible.structuredContent["items"]
    )
    assert explicitly_nonveg.isError is False
    assert explicitly_nonveg.structuredContent["items"] == []
    assert explicitly_nonveg.structuredContent["total"] == 0


def test_mcp_jain_menu_uses_verified_compatibility_and_city_profile_default(
    mcp_context,
):
    test_session, mount, test_app = mcp_context
    _, token = create_user(
        test_session,
        email="jain-menu@example.com",
        diet="jain",
    )

    async def operation(session: ClientSession):
        restaurants = await session.call_tool(
            "search_restaurants",
            {"page_size": 5},
        )
        menu = await session.call_tool(
            "get_menu",
            {"restaurant_id": "R001", "page_size": 100},
        )
        return restaurants, menu

    restaurants, menu = run_mcp(mount, test_app, operation, token=token)
    assert restaurants.isError is False
    assert all(
        item["city"] == "Bengaluru"
        for item in restaurants.structuredContent["items"]
    )
    assert menu.isError is False
    assert menu.structuredContent["items"]
    assert all(
        item["veg_type"] == "veg" and item["jain_friendly"] is True
        for item in menu.structuredContent["items"]
    )


def test_mcp_add_to_cart_returns_safe_rejection_without_mutating_cart(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="mcp-diet-guard@example.com")

    async def operation(session: ClientSession):
        blocked = await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0002", "quantity": 1},
        )
        cart = await session.call_tool("view_cart", {})
        return blocked, cart

    blocked, cart = run_mcp(mount, test_app, operation, token=token)
    assert blocked.isError is True
    error_text = blocked.content[0].text
    payload = json.loads(error_text[error_text.index("{"):])
    assert payload["code"] == "DIET_CONFLICT"
    assert "Vegetarian" in payload["message"]
    assert payload["rejection"]["alternatives"]
    assert cart.structuredContent["items"] == []


def test_mcp_remove_from_cart_removes_only_the_requested_item(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="remove-from-cart@example.com")

    async def operation(session: ClientSession):
        await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 2},
        )
        await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0005", "quantity": 1},
        )
        removed = await session.call_tool(
            "remove_from_cart",
            {"dish_id": "D0001"},
        )
        cart = await session.call_tool("view_cart", {})
        return removed, cart

    removed, cart = run_mcp(mount, test_app, operation, token=token)

    assert removed.isError is False
    assert [item["dish_id"] for item in cart.structuredContent["items"]] == [
        "D0005"
    ]


def test_mcp_list_orders_is_scoped_to_authenticated_user(mcp_context):
    test_session, mount, test_app = mcp_context
    _, owner_token = create_user(test_session, email="orders-owner@example.com")
    _, other_token = create_user(test_session, email="orders-other@example.com")

    async def place_and_list(session: ClientSession):
        await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
        )
        preview = await session.call_tool("preview_order", {})
        await session.call_tool(
            "confirm_checkout",
            {
                "confirmation_id": preview.structuredContent[
                    "confirmation_id"
                ],
                "approval_type": "standard",
                "confirmed": True,
            },
        )
        placed = await session.call_tool(
            "place_order",
            {
                "confirmation_id": preview.structuredContent["confirmation_id"],
                "confirmed": True,
            },
        )
        orders = await session.call_tool("list_orders", {})
        return placed, orders

    placed, owner_orders = run_mcp(
        mount,
        test_app,
        place_and_list,
        token=owner_token,
    )

    async def list_only(session: ClientSession):
        return await session.call_tool("list_orders", {})

    other_orders = run_mcp(mount, test_app, list_only, token=other_token)

    assert placed.isError is False
    assert owner_orders.isError is False
    assert owner_orders.structuredContent["total"] == 1
    assert owner_orders.structuredContent["items"][0]["id"] == (
        placed.structuredContent["id"]
    )
    assert other_orders.isError is False
    assert other_orders.structuredContent == {"items": [], "total": 0}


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


def test_mcp_add_to_cart_defaults_unspecified_quantity_to_one(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="default-quantity@example.com")

    async def operation(session: ClientSession):
        added = await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0001"},
        )
        cart = await session.call_tool("view_cart", {})
        return added, cart

    added, cart = run_mcp(mount, test_app, operation, token=token)

    assert added.isError is False
    assert cart.structuredContent["items"][0]["quantity"] == 1
    assert cart.structuredContent["subtotal"] == 343


def test_mcp_add_to_cart_enforces_profile_diet_without_mutating_cart(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="veg-mcp-guardrail@example.com")

    async def operation(session: ClientSession):
        rejected = await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0002", "quantity": 1},
        )
        cart = await session.call_tool("view_cart", {})
        return rejected, cart

    rejected, cart = run_mcp(mount, test_app, operation, token=token)
    error_message = " ".join(
        item.text
        for item in rejected.content
        if hasattr(item, "text") and item.text
    )

    assert rejected.isError is True
    assert "profile diet preference is Vegetarian" in error_message
    assert "Non-Vegetarian" in error_message
    assert cart.structuredContent["items"] == []


def test_mcp_rechecks_diet_after_a_valid_checkout_preview(mcp_context):
    test_session, mount, test_app = mcp_context
    user, token = create_user(test_session, email="changed-mcp-diet@example.com")
    with test_session.begin() as db:
        db_user = db.get(User, user.id)
        assert db_user is not None
        db_user.diet = "nonveg"

    added, preview, _ = preview_cart(
        mount,
        test_app,
        token,
        dish_id="D0002",
    )
    assert added.isError is False
    assert preview.isError is False

    with test_session.begin() as db:
        db_user = db.get(User, user.id)
        assert db_user is not None
        db_user.diet = "veg"

    async def operation(session: ClientSession):
        rejected = await session.call_tool(
            "place_order",
            {
                "confirmation_id": preview.structuredContent["confirmation_id"],
                "confirmed": True,
            },
        )
        cart = await session.call_tool("view_cart", {})
        return rejected, cart

    rejected, cart = run_mcp(mount, test_app, operation, token=token)
    error_message = " ".join(
        item.text
        for item in rejected.content
        if hasattr(item, "text") and item.text
    )

    assert rejected.isError is True
    assert "profile diet preference is Vegetarian" in error_message
    assert cart.structuredContent["items"][0]["dish_id"] == "D0002"
    assert cart.structuredContent["items"][0]["dietary_allowed"] is False
    with test_session() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 0


def test_mcp_preview_creates_confirmation_without_order_or_cart_clear(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="preview@example.com")

    added, preview, _ = preview_cart(mount, test_app, token)

    assert added.isError is False
    assert preview.isError is False
    assert preview.structuredContent["confirmation_id"]
    assert preview.structuredContent["delivery_address"] == "123 MCP Street"
    assert preview.structuredContent["items"][0]["dish_id"] == "D0001"
    assert preview.structuredContent["final_total"] == 343

    with test_session() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 0
        confirmation = db.scalar(
            select(CheckoutConfirmation).where(
                CheckoutConfirmation.confirmation_hash
                == hash_confirmation_id(
                    preview.structuredContent["confirmation_id"]
                )
            )
        )
        assert confirmation is not None
        assert confirmation.consumed_at is None
        assert confirmation.invalidated_at is None

    async def view(session: ClientSession):
        return await session.call_tool("view_cart", {})

    cart = run_mcp(mount, test_app, view, token=token)
    assert cart.structuredContent["items"][0]["dish_id"] == "D0001"


def test_mcp_empty_cart_preview_is_rejected(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="empty-preview@example.com")

    async def operation(session: ClientSession):
        return await session.call_tool("preview_order", {})

    preview = run_mcp(mount, test_app, operation, token=token)
    assert preview.isError is True


def test_mcp_successful_confirmed_order_placement(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="place@example.com")
    _, preview, _ = preview_cart(mount, test_app, token, quantity=2)

    async def place(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {
                "confirmation_id": preview.structuredContent["confirmation_id"],
                "confirmed": True,
            },
        )

    placed = run_mcp(mount, test_app, place, token=token)

    assert placed.isError is False
    assert placed.structuredContent["status"] == "PLACED"
    assert placed.structuredContent["created_at"].endswith("Z")
    assert placed.structuredContent["lifecycle"]["next_expected_stage"] == "ACCEPTED"
    assert (
        placed.structuredContent["lifecycle"]["stages"][0]["occurred_at"]
        == placed.structuredContent["created_at"]
    )
    assert placed.structuredContent["item_subtotal"] == 686
    assert placed.structuredContent["items"][0]["price"] == 343

    async def view(session: ClientSession):
        return await session.call_tool("view_cart", {})

    cart = run_mcp(mount, test_app, view, token=token)
    assert cart.structuredContent["items"] == []


def test_mcp_keeps_valid_legacy_single_restaurant_confirmation(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="legacy-confirmation@example.com")
    _, preview, _ = preview_cart(mount, test_app, token)
    confirmation_id = preview.structuredContent["confirmation_id"]

    with test_session.begin() as db:
        confirmation = db.scalar(
            select(CheckoutConfirmation).where(
                CheckoutConfirmation.confirmation_hash
                == hash_confirmation_id(confirmation_id)
            )
        )
        assert confirmation is not None
        legacy_snapshot = {
            key: value
            for key, value in confirmation.cart_snapshot.items()
            if key != "restaurant_groups"
        }
        legacy_snapshot["items"] = [
            {
                key: value
                for key, value in item.items()
                if key not in {"restaurant_id", "restaurant_name"}
            }
            for item in legacy_snapshot["items"]
        ]
        confirmation.cart_snapshot = legacy_snapshot
        confirmation.snapshot_hash = sha256(
            json.dumps(
                legacy_snapshot,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
            ).encode("utf-8")
        ).hexdigest()

    async def place(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {"confirmation_id": confirmation_id, "confirmed": True},
        )

    placed = run_mcp(mount, test_app, place, token=token)

    assert placed.isError is False
    assert placed.structuredContent["restaurant_groups"][0]["restaurant_id"] == "R001"


def test_mcp_recovers_persisted_order_after_lost_placement_response(
    mcp_context,
):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="lost-response@example.com")
    _, preview, _ = preview_cart(mount, test_app, token)
    confirmation_id = preview.structuredContent["confirmation_id"]

    async def place(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {"confirmation_id": confirmation_id, "confirmed": True},
        )

    run_mcp(mount, test_app, place, token=token)
    retry_result = run_mcp(mount, test_app, place, token=token)

    assert retry_result.isError is False
    order_id = retry_result.structuredContent["id"]
    with test_session() as db:
        confirmation = db.scalar(
            select(CheckoutConfirmation).where(
                CheckoutConfirmation.confirmation_hash
                == hash_confirmation_id(confirmation_id)
            )
        )
        assert confirmation is not None
        assert confirmation.consumed_at is not None
        assert confirmation.order_id == order_id
        assert db.scalar(select(func.count()).select_from(Order)) == 1


def test_agent_claim_crash_recovers_before_mcp_placement(mcp_context):
    test_session, mount, test_app = mcp_context
    user, token = create_user(test_session, email="claim-crash@example.com")
    _, preview_result, _ = preview_cart(mount, test_app, token)
    preview = preview_result.structuredContent
    store = PendingCheckoutStore(
        PendingCheckoutEncryption(Fernet.generate_key().decode("ascii")),
        claim_lease_seconds=10,
    )
    conversation_id = str(uuid4())
    with test_session() as db:
        db.add(Conversation(id=conversation_id, user_id=user.id))
        db.commit()
        pending = store.create(
            db,
            user_id=user.id,
            conversation_id=conversation_id,
            confirmation_id=preview["confirmation_id"],
            preview=preview,
            expires_at=datetime.fromisoformat(
                preview["expires_at"].replace("Z", "+00:00")
            ),
        )
        claim = store.claim_for_placement(
            db,
            pending=pending,
            user_id=user.id,
            conversation_id=conversation_id,
        )
        pending_id = pending.id

    with test_session() as db:
        confirmation = db.scalar(
            select(CheckoutConfirmation).where(
                CheckoutConfirmation.confirmation_hash
                == hash_confirmation_id(preview["confirmation_id"])
            )
        )
        pending = db.get(PendingCheckout, pending_id)
        assert confirmation is not None
        assert confirmation.consumed_at is None
        assert pending is not None
        assert pending.claim_state == "CLAIMED"
        assert db.scalar(select(func.count()).select_from(Order)) == 0
        pending.claim_lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
        recovered_claim = store.claim_for_placement(
            db,
            pending=pending,
            user_id=user.id,
            conversation_id=conversation_id,
        )
        assert recovered_claim.recovered is True
        assert recovered_claim.claim_id != claim.claim_id

    async def place(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {
                "confirmation_id": preview["confirmation_id"],
                "confirmed": True,
            },
        )

    placed = run_mcp(mount, test_app, place, token=token)
    assert placed.isError is False
    with test_session() as db:
        pending = db.get(PendingCheckout, pending_id)
        assert pending is not None
        assert store.complete_claim(
            db,
            pending=pending,
            claim_id=recovered_claim.claim_id,
            user_id=user.id,
            conversation_id=conversation_id,
            order_id=placed.structuredContent["id"],
        )
        db.refresh(pending)
        confirmation = db.scalar(
            select(CheckoutConfirmation).where(
                CheckoutConfirmation.confirmation_hash
                == hash_confirmation_id(preview["confirmation_id"])
            )
        )
        assert pending.claim_state == "COMPLETED"
        assert pending.order_id == placed.structuredContent["id"]
        assert pending.consumed_at is not None
        assert confirmation is not None
        assert confirmation.consumed_at is not None
        assert confirmation.order_id == pending.order_id
        assert db.scalar(select(func.count()).select_from(Order)) == 1


def test_agent_claim_recovers_mcp_commit_after_response_loss(mcp_context):
    test_session, mount, test_app = mcp_context
    user, token = create_user(test_session, email="claim-lost-response@example.com")
    _, preview_result, _ = preview_cart(mount, test_app, token)
    preview = preview_result.structuredContent
    store = PendingCheckoutStore(
        PendingCheckoutEncryption(Fernet.generate_key().decode("ascii")),
        claim_lease_seconds=10,
    )
    conversation_id = str(uuid4())
    with test_session() as db:
        db.add(Conversation(id=conversation_id, user_id=user.id))
        db.commit()
        pending = store.create(
            db,
            user_id=user.id,
            conversation_id=conversation_id,
            confirmation_id=preview["confirmation_id"],
            preview=preview,
            expires_at=datetime.fromisoformat(
                preview["expires_at"].replace("Z", "+00:00")
            ),
        )
        claim = store.claim_for_placement(
            db,
            pending=pending,
            user_id=user.id,
            conversation_id=conversation_id,
        )
        pending_id = pending.id

    async def place(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {
                "confirmation_id": preview["confirmation_id"],
                "confirmed": True,
            },
        )

    run_mcp(mount, test_app, place, token=token)
    with test_session() as db:
        confirmation = db.scalar(
            select(CheckoutConfirmation).where(
                CheckoutConfirmation.confirmation_hash
                == hash_confirmation_id(preview["confirmation_id"])
            )
        )
        pending = db.get(PendingCheckout, pending_id)
        assert confirmation is not None
        assert confirmation.consumed_at is not None
        assert pending is not None
        assert pending.claim_state == "CLAIMED"
        assert pending.consumed_at is None
        assert db.scalar(select(func.count()).select_from(Order)) == 1
        pending.claim_lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
        recovered_claim = store.claim_for_placement(
            db,
            pending=pending,
            user_id=user.id,
            conversation_id=conversation_id,
        )
        assert recovered_claim.recovered is True
        assert recovered_claim.claim_id != claim.claim_id

    reconciled = run_mcp(mount, test_app, place, token=token)
    assert reconciled.isError is False
    with test_session() as db:
        pending = db.get(PendingCheckout, pending_id)
        assert pending is not None
        assert store.complete_claim(
            db,
            pending=pending,
            claim_id=recovered_claim.claim_id,
            user_id=user.id,
            conversation_id=conversation_id,
            order_id=reconciled.structuredContent["id"],
        )
        db.refresh(pending)
        confirmation = db.scalar(
            select(CheckoutConfirmation).where(
                CheckoutConfirmation.confirmation_hash
                == hash_confirmation_id(preview["confirmation_id"])
            )
        )
        assert pending.claim_state == "COMPLETED"
        assert pending.order_id == reconciled.structuredContent["id"]
        assert confirmation is not None
        assert confirmation.order_id == pending.order_id
        assert db.scalar(select(func.count()).select_from(Order)) == 1


def test_committed_mcp_order_is_reconciled_without_completing_invalidated_claim(
    mcp_context,
):
    test_session, mount, test_app = mcp_context
    user, token = create_user(
        test_session,
        email="invalidated-after-mcp-commit@example.com",
    )
    _, preview_result, _ = preview_cart(mount, test_app, token)
    preview = preview_result.structuredContent
    store = PendingCheckoutStore(
        PendingCheckoutEncryption(Fernet.generate_key().decode("ascii")),
        claim_lease_seconds=10,
    )
    conversation_id = str(uuid4())
    with test_session() as db:
        db.add(Conversation(id=conversation_id, user_id=user.id))
        db.commit()
        pending = store.create(
            db,
            user_id=user.id,
            conversation_id=conversation_id,
            confirmation_id=preview["confirmation_id"],
            preview=preview,
            expires_at=datetime.fromisoformat(
                preview["expires_at"].replace("Z", "+00:00")
            ),
        )
        claim = store.claim_for_placement(
            db,
            pending=pending,
            user_id=user.id,
            conversation_id=conversation_id,
        )
        pending_id = pending.id

    async def place(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {
                "confirmation_id": preview["confirmation_id"],
                "confirmed": True,
            },
        )

    committed = run_mcp(mount, test_app, place, token=token)
    assert committed.isError is False
    with test_session() as db:
        invalidate_agent_pending_checkouts(db, user_id=user.id)
        db.commit()
        pending = db.get(PendingCheckout, pending_id)
        assert pending is not None
        assert pending.claim_state == "INVALIDATED"
        invalidated_at = pending.invalidated_at

    reconciled = run_mcp(mount, test_app, place, token=token)
    assert reconciled.isError is False
    assert reconciled.structuredContent["id"] == committed.structuredContent["id"]
    with test_session() as db:
        pending = db.get(PendingCheckout, pending_id)
        assert pending is not None
        completion = store.complete_claim(
            db,
            pending=pending,
            claim_id=claim.claim_id,
            user_id=user.id,
            conversation_id=conversation_id,
            order_id=reconciled.structuredContent["id"],
        )
        db.refresh(pending)
        confirmation = db.scalar(
            select(CheckoutConfirmation).where(
                CheckoutConfirmation.confirmation_hash
                == hash_confirmation_id(preview["confirmation_id"])
            )
        )
        assert completion is False
        assert pending.claim_state == "INVALIDATED"
        assert pending.invalidated_at == invalidated_at
        assert pending.completed_at is None
        assert pending.order_id is None
        assert confirmation is not None
        assert confirmation.consumed_at is not None
        assert confirmation.order_id == committed.structuredContent["id"]
        assert db.scalar(select(func.count()).select_from(Order)) == 1


@pytest.mark.parametrize("confirmed", [None, False])
def test_mcp_place_order_requires_explicit_confirmation(
    mcp_context,
    confirmed,
):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email=f"consent-{confirmed}.example.com")
    _, preview, _ = preview_cart(mount, test_app, token)

    async def place(session: ClientSession):
        arguments = {
            "confirmation_id": preview.structuredContent["confirmation_id"],
        }
        if confirmed is not None:
            arguments["confirmed"] = confirmed
        return await session.call_tool("place_order", arguments)

    placed = run_mcp(mount, test_app, place, token=token)
    assert placed.isError is True

    with test_session() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 0


def test_mcp_high_value_order_requires_two_persisted_approvals(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="high-value@example.com")
    with test_session.begin() as db:
        db.get(Dish, "D0001").price = 2_100

    _, preview, _ = preview_cart(
        mount,
        test_app,
        token,
        confirm_standard=False,
    )
    confirmation_id = preview.structuredContent["confirmation_id"]
    assert preview.structuredContent["requires_high_value_approval"] is True
    assert preview.structuredContent["high_value_confirmed"] is False

    def approve(approval_type: str):
        async def operation(session: ClientSession):
            return await session.call_tool(
                "confirm_checkout",
                {
                    "confirmation_id": confirmation_id,
                    "approval_type": approval_type,
                    "confirmed": True,
                },
            )

        return run_mcp(mount, test_app, operation, token=token)

    high_first = approve("high_value")
    assert high_first.isError is True

    standard = approve("standard")
    assert standard.isError is False
    assert standard.structuredContent["standard_confirmed"] is True
    assert standard.structuredContent["high_value_confirmed"] is False

    def place():
        async def operation(session: ClientSession):
            return await session.call_tool(
                "place_order",
                {"confirmation_id": confirmation_id, "confirmed": True},
            )

        return run_mcp(mount, test_app, operation, token=token)

    missing_second_approval = place()
    assert missing_second_approval.isError is True

    high_value = approve("high_value")
    assert high_value.isError is False
    assert high_value.structuredContent["high_value_confirmed"] is True
    placed = place()
    assert placed.isError is False

    with test_session() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 1


def test_mcp_place_order_requires_confirmation_id(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="missing-id@example.com")

    async def place(session: ClientSession):
        return await session.call_tool("place_order", {"confirmed": True})

    placed = run_mcp(mount, test_app, place, token=token)
    assert placed.isError is True


def test_mcp_place_order_requires_standard_approval(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="standard-required@example.com")
    _, preview, standard = preview_cart(
        mount,
        test_app,
        token,
        confirm_standard=False,
    )
    confirmation_id = preview.structuredContent["confirmation_id"]

    async def place(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {"confirmation_id": confirmation_id, "confirmed": True},
        )

    missing_approval = run_mcp(mount, test_app, place, token=token)
    assert missing_approval.isError is True
    assert standard is None

    async def approve(session: ClientSession):
        return await session.call_tool(
            "confirm_checkout",
            {
                "confirmation_id": confirmation_id,
                "approval_type": "standard",
                "confirmed": True,
            },
        )

    approved = run_mcp(mount, test_app, approve, token=token)
    placed = run_mcp(mount, test_app, place, token=token)
    assert approved.isError is False
    assert placed.isError is False


def test_mcp_confirmation_ownership_invalid_id_expiry_and_reuse(mcp_context):
    test_session, mount, test_app = mcp_context
    _, owner_token = create_user(test_session, email="owner-confirm@example.com")
    _, other_token = create_user(test_session, email="other-confirm@example.com")
    _, preview, _ = preview_cart(mount, test_app, owner_token)
    confirmation_id = preview.structuredContent["confirmation_id"]

    def place_with(token: str, value: str):
        async def operation(session: ClientSession):
            return await session.call_tool(
                "place_order",
                {"confirmation_id": value, "confirmed": True},
            )

        return run_mcp(mount, test_app, operation, token=token)

    invalid = place_with(owner_token, "invalid-confirmation")
    mismatch = place_with(other_token, confirmation_id)
    assert invalid.isError is True
    assert mismatch.isError is True

    with test_session() as db:
        confirmation = db.scalar(
            select(CheckoutConfirmation).where(
                CheckoutConfirmation.confirmation_hash
                == hash_confirmation_id(confirmation_id)
            )
        )
        assert confirmation is not None
        confirmation.created_at = datetime.now(UTC) - timedelta(hours=2)
        confirmation.expires_at = datetime.now(UTC) - timedelta(hours=1)
        db.commit()

    expired = place_with(owner_token, confirmation_id)
    assert expired.isError is True

    _, fresh_preview, _ = preview_cart(mount, test_app, owner_token)
    fresh_id = fresh_preview.structuredContent["confirmation_id"]
    first = place_with(owner_token, fresh_id)
    replay = place_with(owner_token, fresh_id)
    assert first.isError is False
    assert replay.isError is False
    assert replay.structuredContent["id"] == first.structuredContent["id"]
    with test_session() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 1


def test_mcp_cart_and_checkout_changes_invalidate_confirmation(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="invalidate@example.com")
    _, preview, _ = preview_cart(mount, test_app, token)
    confirmation_id = preview.structuredContent["confirmation_id"]

    async def add(session: ClientSession):
        return await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
        )

    assert run_mcp(mount, test_app, add, token=token).isError is False

    async def place(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {"confirmation_id": confirmation_id, "confirmed": True},
        )

    stale = run_mcp(mount, test_app, place, token=token)
    assert stale.isError is True

    with test_session() as db:
        confirmation = db.scalar(
            select(CheckoutConfirmation).where(
                CheckoutConfirmation.confirmation_hash
                == hash_confirmation_id(confirmation_id)
            )
        )
        assert confirmation is not None
        assert confirmation.invalidated_at is not None


def test_mcp_quantity_change_invalidates_confirmation(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="quantity-change@example.com")
    _, preview, _ = preview_cart(mount, test_app, token)
    confirmation_id = preview.structuredContent["confirmation_id"]

    async def add_quantity(session: ClientSession):
        return await session.call_tool(
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 2},
        )

    assert run_mcp(mount, test_app, add_quantity, token=token).isError is False

    async def place(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {"confirmation_id": confirmation_id, "confirmed": True},
        )

    stale = run_mcp(mount, test_app, place, token=token)
    assert stale.isError is True


def test_mcp_remove_and_clear_invalidate_confirmations(mcp_context):
    test_session, mount, test_app = mcp_context
    user, token = create_user(test_session, email="remove-clear@example.com")
    _, preview, _ = preview_cart(mount, test_app, token)
    removed_id = preview.structuredContent["confirmation_id"]

    with test_session() as db:
        remove_cart_item(db, user_id=user.id, dish_id="D0001")

    async def place_removed(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {"confirmation_id": removed_id, "confirmed": True},
        )

    removed = run_mcp(mount, test_app, place_removed, token=token)
    assert removed.isError is True

    _, clear_preview, _ = preview_cart(mount, test_app, token)
    clear_id = clear_preview.structuredContent["confirmation_id"]
    with test_session() as db:
        clear_cart(db, user_id=user.id)

    async def place_cleared(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {"confirmation_id": clear_id, "confirmed": True},
        )

    cleared = run_mcp(mount, test_app, place_cleared, token=token)
    assert cleared.isError is True


def test_mcp_price_address_and_restaurant_changes_invalidate_confirmation(
    mcp_context,
):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="snapshot@example.com")
    _, preview, _ = preview_cart(mount, test_app, token)
    confirmation_id = preview.structuredContent["confirmation_id"]

    with test_session() as db:
        dish = db.get(Dish, "D0001")
        assert dish is not None
        dish.price += 1
        db.commit()

    async def place(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {"confirmation_id": confirmation_id, "confirmed": True},
        )

    price_changed = run_mcp(mount, test_app, place, token=token)
    assert price_changed.isError is True

    _, address_preview, _ = preview_cart(mount, test_app, token)
    address_id = address_preview.structuredContent["confirmation_id"]
    with test_session() as db:
        user = db.scalar(select(User).where(User.email == "snapshot@example.com"))
        assert user is not None
        user.address = "Changed address"
        db.commit()

    async def place_address(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {"confirmation_id": address_id, "confirmed": True},
        )

    address_changed = run_mcp(mount, test_app, place_address, token=token)
    assert address_changed.isError is True

    _, closure_preview, _ = preview_cart(mount, test_app, token)
    closure_id = closure_preview.structuredContent["confirmation_id"]
    with test_session() as db:
        restaurant = db.get(Restaurant, "R001")
        assert restaurant is not None
        restaurant.is_open = False
        db.commit()

    async def place_closure(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {"confirmation_id": closure_id, "confirmed": True},
        )

    closed = run_mcp(mount, test_app, place_closure, token=token)
    assert closed.isError is True


def test_mcp_failed_order_creation_does_not_consume_confirmation(
    mcp_context,
    monkeypatch,
):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="failure@example.com")
    _, preview, _ = preview_cart(mount, test_app, token)
    confirmation_id = preview.structuredContent["confirmation_id"]

    def fail_place(*args, **kwargs):
        raise CommerceError(500, "Simulated order creation failure")

    monkeypatch.setattr(
        "app.services.confirmation_service.place_order_service",
        fail_place,
    )

    async def place(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {"confirmation_id": confirmation_id, "confirmed": True},
        )

    failed = run_mcp(mount, test_app, place, token=token)
    assert failed.isError is True

    with test_session() as db:
        confirmation = db.scalar(
            select(CheckoutConfirmation).where(
                CheckoutConfirmation.confirmation_hash
                == hash_confirmation_id(confirmation_id)
            )
        )
        assert confirmation is not None
        assert confirmation.consumed_at is None
        assert db.scalar(select(func.count()).select_from(Order)) == 0

    async def view(session: ClientSession):
        return await session.call_tool("view_cart", {})

    cart = run_mcp(mount, test_app, view, token=token)
    assert cart.structuredContent["items"][0]["dish_id"] == "D0001"


def test_mcp_confirmation_database_constraints(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="constraint@example.com")
    _, preview, _ = preview_cart(mount, test_app, token)
    confirmation_id = preview.structuredContent["confirmation_id"]

    with test_session() as db:
        confirmation = db.scalar(
            select(CheckoutConfirmation).where(
                CheckoutConfirmation.confirmation_hash
                == hash_confirmation_id(confirmation_id)
            )
        )
        assert confirmation is not None
        confirmation.final_total = confirmation.final_total + 1
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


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
    _, second_token = create_user(
        test_session,
        email="concurrent-second@example.com",
        diet="nonveg",
    )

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
                                            {"dish_id": "D0027", "quantity": 2},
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
    assert second_cart.structuredContent["items"][0]["dish_id"] == "D0027"
    assert second_cart.structuredContent["items"][0]["quantity"] == 2


def test_mcp_concurrent_confirmation_attempts_create_one_order(mcp_context):
    test_session, mount, test_app = mcp_context
    _, token = create_user(test_session, email="concurrent-order@example.com")
    _, preview, _ = preview_cart(mount, test_app, token)
    confirmation_id = preview.structuredContent["confirmation_id"]

    async def concurrent_place() -> tuple[Any, Any]:
        async with mount.lifespan():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=test_app),
                base_url="http://127.0.0.1:8000",
                headers={"Authorization": f"Bearer {token}"},
            ) as first_http:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=test_app),
                    base_url="http://127.0.0.1:8000",
                    headers={"Authorization": f"Bearer {token}"},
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
                                    return await asyncio.gather(
                                        first.call_tool(
                                            "place_order",
                                            {
                                                "confirmation_id": confirmation_id,
                                                "confirmed": True,
                                            },
                                        ),
                                        second.call_tool(
                                            "place_order",
                                            {
                                                "confirmation_id": confirmation_id,
                                                "confirmed": True,
                                            },
                                        ),
                                    )

    first, second = asyncio.run(concurrent_place())
    assert all(not result.isError for result in (first, second))
    assert (
        first.structuredContent["id"]
        == second.structuredContent["id"]
    )

    with test_session() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 1


def test_mcp_track_and_cancel_ownership_and_lifecycle(mcp_context):
    test_session, mount, test_app = mcp_context
    _, owner_token = create_user(test_session, email="track-owner@example.com")
    _, other_token = create_user(test_session, email="track-other@example.com")
    _, preview, _ = preview_cart(mount, test_app, owner_token)

    async def place(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {
                "confirmation_id": preview.structuredContent["confirmation_id"],
                "confirmed": True,
            },
        )

    placed = run_mcp(mount, test_app, place, token=owner_token)
    order_id = placed.structuredContent["id"]

    def track_with(token: str, value: str):
        async def operation(session: ClientSession):
            return await session.call_tool("track_order", {"order_id": value})

        return run_mcp(mount, test_app, operation, token=token)

    own_track = track_with(owner_token, order_id)
    other_track = track_with(other_token, order_id)
    missing_track = track_with(owner_token, "missing-order")
    assert own_track.isError is False
    assert own_track.structuredContent["status"] == "PLACED"
    assert own_track.structuredContent["created_at"].endswith("Z")
    assert (
        own_track.structuredContent["lifecycle"]["next_expected_stage"]
        == "ACCEPTED"
    )
    assert (
        own_track.structuredContent["lifecycle"]["stages"][0][
            "occurred_at"
        ].endswith("Z")
    )
    assert own_track.structuredContent["items"][0]["dish_id"] == "D0001"
    assert other_track.isError is True
    assert missing_track.isError is True

    def cancel_with(token: str, value: str):
        async def operation(session: ClientSession):
            return await session.call_tool("cancel_order", {"order_id": value})

        return run_mcp(mount, test_app, operation, token=token)

    other_cancel = cancel_with(other_token, order_id)
    own_cancel = cancel_with(owner_token, order_id)
    replay_cancel = cancel_with(owner_token, order_id)
    missing_cancel = cancel_with(owner_token, "missing-order")
    assert other_cancel.isError is True
    assert own_cancel.isError is False
    assert own_cancel.structuredContent["status"] == "CANCELLED"
    assert replay_cancel.isError is True
    assert missing_cancel.isError is True

    _, delivered_preview, _ = preview_cart(mount, test_app, owner_token)
    async def place_delivered(session: ClientSession):
        return await session.call_tool(
            "place_order",
            {
                "confirmation_id": delivered_preview.structuredContent[
                    "confirmation_id"
                ],
                "confirmed": True,
            },
        )

    delivered_placed = run_mcp(
        mount,
        test_app,
        place_delivered,
        token=owner_token,
    )
    delivered_id = delivered_placed.structuredContent["id"]
    with test_session() as db:
        order = db.scalar(select(Order).where(Order.id == delivered_id))
        assert order is not None
        for status in (
            OrderStatus.ACCEPTED,
            OrderStatus.PREPARING,
            OrderStatus.OUT_FOR_DELIVERY,
            OrderStatus.DELIVERED,
        ):
            transition_order_status(db, order=order, next_status=status)

    delivered_cancel = cancel_with(owner_token, delivered_id)
    assert delivered_cancel.isError is True


def test_mcp_multi_restaurant_cart_combined_checkout_and_validation(mcp_context):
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
            {"dish_id": "D0027", "quantity": 1},
        )
        cart = await session.call_tool("view_cart", {})
        preview = await session.call_tool("preview_order", {})
        await session.call_tool(
            "confirm_checkout",
            {
                "confirmation_id": preview.structuredContent[
                    "confirmation_id"
                ],
                "approval_type": "standard",
                "confirmed": True,
            },
        )
        placed = await session.call_tool(
            "place_order",
            {
                "confirmation_id": preview.structuredContent["confirmation_id"],
                "confirmed": True,
            },
        )
        return (
            invalid_dish,
            invalid_quantity,
            unavailable_dish,
            unknown_argument,
            mixed,
            cart,
            preview,
            placed,
        )

    (
        invalid_dish,
        invalid_quantity,
        unavailable_dish,
        unknown_argument,
        mixed,
        cart,
        preview,
        placed,
    ) = run_mcp(mount, test_app, operation, token=token)

    assert invalid_dish.isError is True
    assert invalid_quantity.isError is True
    assert unavailable_dish.isError is True
    assert unknown_argument.isError is True
    assert mixed.isError is False
    assert len(cart.structuredContent["restaurant_groups"]) == 2
    assert len(preview.structuredContent["restaurant_groups"]) == 2
    assert placed.isError is False
    assert len(placed.structuredContent["restaurant_groups"]) == 2
    with test_session() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 1
