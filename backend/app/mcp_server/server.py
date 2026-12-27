from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
import json
from typing import Annotated, Literal

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.fastmcp.server import AuthSettings
from pydantic import Field
from sqlalchemy.orm import Session
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import get_settings
from app.database import SessionLocal
from app.schemas.commerce import (
    CartRead,
    ConfirmationPreviewRead,
    DishListResponse,
    OrderListResponse,
    OrderRead,
    RestaurantListResponse,
)
from app.models.user import User
from app.services.cart_service import (
    add_to_cart,
    remove_cart_item,
    update_cart_item,
    view_cart,
)
from app.services.confirmation_service import (
    consume_checkout_confirmation,
    record_checkout_approval,
    create_checkout_preview,
)
from app.services.errors import CommerceError
from app.services.order_service import (
    cancel_order,
    get_order,
    list_orders,
)
from app.services.restaurant_service import (
    list_dishes_page,
    search_restaurants,
)
from app.mcp_server.auth import JwtTokenVerifier, get_authenticated_user_id


def _raise_tool_error(exc: CommerceError) -> None:
    if exc.code is None:
        raise ToolError(exc.detail) from exc
    raise ToolError(
        json.dumps(
            {
                "code": exc.code,
                "message": exc.detail,
                **exc.metadata,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    ) from exc


def _load_active_user(db: Session, user_id: str) -> User:
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise ToolError("Authentication required")
    return user


def _forbid_extra_arguments(server: FastMCP, tool_name: str) -> None:
    tool = server._tool_manager._tools[tool_name]
    arg_model = tool.fn_metadata.arg_model
    arg_model.model_config["extra"] = "forbid"
    arg_model.model_rebuild(force=True)
    tool.parameters = arg_model.model_json_schema()


def create_mcp_server(
    *,
    session_factory: Callable[[], Session] = SessionLocal,
) -> FastMCP:
    settings = get_settings()
    auth = AuthSettings(
        issuer_url=settings.mcp_issuer_url,
        resource_server_url=settings.mcp_resource_server_url,
        validate_token_resource=False,
    )
    server = FastMCP(
        "Twiggy Genie MCP",
        instructions=(
            "Authenticated Twiggy food discovery, cart, checkout, and order tools. "
            "Use the bearer token supplied by the MCP client."
        ),
        streamable_http_path="/",
        json_response=True,
        stateless_http=True,
        token_verifier=JwtTokenVerifier(session_factory),
        auth=auth,
    )

    @server.tool(
        name="search_restaurants",
        description="Search and filter restaurants from the Twiggy dataset.",
        structured_output=True,
    )
    def search_restaurants_tool(
        search: Annotated[
            str | None,
            Field(min_length=1, max_length=100),
        ] = None,
        city: Annotated[
            str | None,
            Field(min_length=1, max_length=100),
        ] = None,
        cuisine: Annotated[
            str | None,
            Field(min_length=1, max_length=100),
        ] = None,
        vegetarian: bool | None = None,
        min_rating: Annotated[
            float | None,
            Field(ge=0, le=5),
        ] = None,
        price_min: Annotated[
            int | None,
            Field(ge=1, le=4),
        ] = None,
        price_max: Annotated[
            int | None,
            Field(ge=1, le=4),
        ] = None,
        page: Annotated[int, Field(ge=1)] = 1,
        page_size: Annotated[int, Field(ge=1, le=100)] = 20,
        ctx: Context | None = None,
    ) -> RestaurantListResponse:
        user_id = get_authenticated_user_id()
        if (
            price_min is not None
            and price_max is not None
            and price_min > price_max
        ):
            raise ToolError("price_min cannot exceed price_max")
        with session_factory() as db:
            user = _load_active_user(db, user_id)
            return search_restaurants(
                db,
                search=search,
                city=user.city if city is None else city,
                cuisine=cuisine,
                vegetarian=vegetarian,
                min_rating=min_rating,
                price_min=price_min,
                price_max=price_max,
                page=page,
                page_size=page_size,
            )

    @server.tool(
        name="get_menu",
        description="Retrieve a restaurant menu with dietary and availability details.",
        structured_output=True,
    )
    def get_menu_tool(
        restaurant_id: Annotated[
            str,
            Field(min_length=1, max_length=16),
        ],
        category: Annotated[
            str | None,
            Field(min_length=1, max_length=100),
        ] = None,
        veg_type: Literal["veg", "egg", "nonveg"] | None = None,
        page: Annotated[int, Field(ge=1)] = 1,
        page_size: Annotated[int, Field(ge=1, le=100)] = 25,
        ctx: Context | None = None,
    ) -> DishListResponse:
        user_id = get_authenticated_user_id()
        try:
            with session_factory() as db:
                user = _load_active_user(db, user_id)
                return list_dishes_page(
                    db,
                    restaurant_id,
                    category=category,
                    veg_type=veg_type,
                    page=page,
                    page_size=page_size,
                    user=user,
                )
        except CommerceError as exc:
            _raise_tool_error(exc)
        raise AssertionError("unreachable")

    @server.tool(
        name="add_to_cart",
        description=(
            "Add a dish to the authenticated user's cart when it satisfies "
            "their current diet, allergen, and availability restrictions. "
            "If quantity is omitted, add exactly one; quantity must be 1 to 100."
        ),
        structured_output=True,
    )
    def add_to_cart_tool(
        dish_id: Annotated[
            str,
            Field(min_length=1, max_length=16),
        ],
        quantity: Annotated[int, Field(ge=1, le=100)] = 1,
        max_total: Annotated[int | None, Field(ge=0, le=1_000_000)] = None,
        ctx: Context | None = None,
    ) -> CartRead:
        user_id = get_authenticated_user_id()
        try:
            with session_factory() as db:
                return add_to_cart(
                    db,
                    user_id=user_id,
                    dish_id=dish_id,
                    quantity=quantity,
                    requested_max_total=max_total,
                )
        except CommerceError as exc:
            _raise_tool_error(exc)
        raise AssertionError("unreachable")

    @server.tool(
        name="remove_from_cart",
        description=(
            "Remove one dish from the authenticated user's cart. Use the dish ID "
            "from view_cart when the requested item is ambiguous."
        ),
        structured_output=True,
    )
    def remove_from_cart_tool(
        dish_id: Annotated[
            str,
            Field(min_length=1, max_length=16),
        ],
        ctx: Context | None = None,
    ) -> CartRead:
        user_id = get_authenticated_user_id()
        try:
            with session_factory() as db:
                return remove_cart_item(
                    db,
                    user_id=user_id,
                    dish_id=dish_id,
                )
        except CommerceError as exc:
            _raise_tool_error(exc)
        raise AssertionError("unreachable")

    @server.tool(
        name="set_cart_quantity",
        description=(
            "Set a dish's exact quantity in the authenticated user's cart. "
            "Use this for requests such as 'make it two'; first view the cart "
            "and clarify if the dish is ambiguous."
        ),
        structured_output=True,
    )
    def set_cart_quantity_tool(
        dish_id: Annotated[
            str,
            Field(min_length=1, max_length=16),
        ],
        quantity: Annotated[int, Field(ge=1, le=100)],
        max_total: Annotated[int | None, Field(ge=0, le=1_000_000)] = None,
        ctx: Context | None = None,
    ) -> CartRead:
        user_id = get_authenticated_user_id()
        try:
            with session_factory() as db:
                return update_cart_item(
                    db,
                    user_id=user_id,
                    dish_id=dish_id,
                    quantity=quantity,
                    requested_max_total=max_total,
                )
        except CommerceError as exc:
            _raise_tool_error(exc)
        raise AssertionError("unreachable")

    @server.tool(
        name="view_cart",
        description="View the authenticated user's cart and backend-calculated subtotal.",
        structured_output=True,
    )
    def view_cart_tool(
        max_total: Annotated[int | None, Field(ge=0, le=1_000_000)] = None,
        ctx: Context | None = None,
    ) -> CartRead:
        user_id = get_authenticated_user_id()
        try:
            with session_factory() as db:
                return view_cart(db, user_id, requested_max_total=max_total)
        except CommerceError as exc:
            _raise_tool_error(exc)
        raise AssertionError("unreachable")

    @server.tool(
        name="preview_order",
        description=(
            "Calculate a checkout preview and create a secure, expiring "
            "confirmation ID for the authenticated user's cart."
        ),
        structured_output=True,
    )
    def preview_order_tool(
        max_total: Annotated[int | None, Field(ge=0, le=1_000_000)] = None,
        ctx: Context | None = None,
    ) -> ConfirmationPreviewRead:
        user_id = get_authenticated_user_id()
        try:
            with session_factory() as db:
                user = _load_active_user(db, user_id)
                return create_checkout_preview(
                    db,
                    user=user,
                    requested_max_total=max_total,
                )
        except CommerceError as exc:
            _raise_tool_error(exc)
        raise AssertionError("unreachable")

    @server.tool(
        name="confirm_checkout",
        description=(
            "Record one explicit checkout approval. For orders over ₹2,000, "
            "record approval_type='standard' first, then obtain a separate "
            "user approval and call again with approval_type='high_value'."
        ),
        structured_output=True,
    )
    def confirm_checkout_tool(
        confirmation_id: Annotated[
            str,
            Field(min_length=1, max_length=128),
        ],
        approval_type: Literal["standard", "high_value"],
        confirmed: bool,
        ctx: Context | None = None,
    ) -> ConfirmationPreviewRead:
        user_id = get_authenticated_user_id()
        try:
            with session_factory() as db:
                _load_active_user(db, user_id)
                return record_checkout_approval(
                    db,
                    user_id=user_id,
                    confirmation_id=confirmation_id,
                    approval_type=approval_type,
                    confirmed=confirmed,
                )
        except CommerceError as exc:
            _raise_tool_error(exc)
        raise AssertionError("unreachable")

    @server.tool(
        name="place_order",
        description=(
            "Place an order only when confirmed is true and the confirmation "
            "ID is valid, unexpired, owned by the authenticated user, and "
            "matches the current checkout."
        ),
        structured_output=True,
    )
    def place_order_tool(
        confirmation_id: Annotated[
            str,
            Field(min_length=1, max_length=128),
        ],
        confirmed: bool,
        ctx: Context | None = None,
    ) -> OrderRead:
        user_id = get_authenticated_user_id()
        try:
            with session_factory() as db:
                _load_active_user(db, user_id)
                return consume_checkout_confirmation(
                    db,
                    user_id=user_id,
                    confirmation_id=confirmation_id,
                    confirmed=confirmed,
                )
        except CommerceError as exc:
            _raise_tool_error(exc)
        raise AssertionError("unreachable")

    @server.tool(
        name="track_order",
        description="Retrieve an authenticated user's order and current status.",
        structured_output=True,
    )
    def track_order_tool(
        order_id: Annotated[
            str,
            Field(min_length=1, max_length=36),
        ],
        ctx: Context | None = None,
    ) -> OrderRead:
        user_id = get_authenticated_user_id()
        try:
            with session_factory() as db:
                return get_order(db, user_id=user_id, order_id=order_id)
        except CommerceError as exc:
            _raise_tool_error(exc)
        raise AssertionError("unreachable")

    @server.tool(
        name="cancel_order",
        description="Cancel an eligible authenticated user's order.",
        structured_output=True,
    )
    def cancel_order_tool(
        order_id: Annotated[
            str,
            Field(min_length=1, max_length=36),
        ],
        ctx: Context | None = None,
    ) -> OrderRead:
        user_id = get_authenticated_user_id()
        try:
            with session_factory() as db:
                return cancel_order(db, user_id=user_id, order_id=order_id)
        except CommerceError as exc:
            _raise_tool_error(exc)
        raise AssertionError("unreachable")

    @server.tool(
        name="list_orders",
        description=(
            "List the authenticated user's orders, newest first. Use this for "
            "order history or to find an order ID before tracking its details."
        ),
        structured_output=True,
    )
    def list_orders_tool(ctx: Context | None = None) -> OrderListResponse:
        user_id = get_authenticated_user_id()
        with session_factory() as db:
            _load_active_user(db, user_id)
            return list_orders(db, user_id=user_id)

    for tool_name in (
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
    ):
        _forbid_extra_arguments(server, tool_name)

    return server


mcp_server = create_mcp_server()


class MCPMount:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session] = SessionLocal,
    ) -> None:
        self._session_factory = session_factory
        self._app: ASGIApp | None = None

    @asynccontextmanager
    async def lifespan(self) -> AsyncIterator[None]:
        server = create_mcp_server(session_factory=self._session_factory)
        app = server.streamable_http_app()
        self._app = app
        try:
            async with server.session_manager.run():
                yield
        finally:
            self._app = None

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        if self._app is None:
            raise RuntimeError("MCP server lifespan has not started")
        child_scope = scope
        if scope.get("path") == "/mcp":
            child_scope = dict(scope)
            child_scope["path"] = "/"
            child_scope["root_path"] = "/mcp"
        await self._app(child_scope, receive, send)


mcp_mount = MCPMount()
