from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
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
    DishListResponse,
    RestaurantListResponse,
)
from app.services.cart_service import add_to_cart, view_cart
from app.services.errors import CommerceError
from app.services.restaurant_service import (
    list_dishes_page,
    search_restaurants,
)
from app.mcp_server.auth import JwtTokenVerifier, get_authenticated_user_id


def _raise_tool_error(exc: CommerceError) -> None:
    raise ToolError(exc.detail) from exc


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
            "Authenticated Twiggy food discovery and cart tools. "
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
        get_authenticated_user_id()
        if (
            price_min is not None
            and price_max is not None
            and price_min > price_max
        ):
            raise ToolError("price_min cannot exceed price_max")
        with session_factory() as db:
            return search_restaurants(
                db,
                search=search,
                city=city,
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
        get_authenticated_user_id()
        try:
            with session_factory() as db:
                return list_dishes_page(
                    db,
                    restaurant_id,
                    category=category,
                    veg_type=veg_type,
                    page=page,
                    page_size=page_size,
                )
        except CommerceError as exc:
            _raise_tool_error(exc)
        raise AssertionError("unreachable")

    @server.tool(
        name="add_to_cart",
        description="Add a dish to the authenticated user's single-restaurant cart.",
        structured_output=True,
    )
    def add_to_cart_tool(
        dish_id: Annotated[
            str,
            Field(min_length=1, max_length=16),
        ],
        quantity: Annotated[int, Field(ge=1, le=100)],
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
                )
        except CommerceError as exc:
            _raise_tool_error(exc)
        raise AssertionError("unreachable")

    @server.tool(
        name="view_cart",
        description="View the authenticated user's cart and backend-calculated subtotal.",
        structured_output=True,
    )
    def view_cart_tool(ctx: Context | None = None) -> CartRead:
        user_id = get_authenticated_user_id()
        with session_factory() as db:
            return view_cart(db, user_id)

    for tool_name in (
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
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
