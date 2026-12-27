import math
import re
import time
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import jwt
from pydantic import Field
from sqlalchemy import func, or_, select

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from app.config import Settings, get_settings
from app.database import SessionLocal
from app.models.dish import Dish
from app.models.restaurant import Restaurant
from app.models.user import User
from app.schemas.mcp import (
    AcknowledgmentOutput,
    CartOutput,
    CheckoutPreviewOutput,
    MenuOutput,
    OrderOutput,
    OrdersOutput,
    RestaurantSearchOutput,
    UsualOrdersOutput,
)
from app.services.commerce_service import (
    add_cart_item,
    acknowledge_high_value_confirmation,
    advance_order_lifecycle,
    cancel_order,
    clear_cart,
    dish_profile_conflicts,
    filter_dishes_by_diet,
    get_usual_orders,
    place_confirmed_order,
    preview_confirmed_order,
    read_cart,
    remove_cart_item,
    serialize_order,
    update_cart_item,
)
from app.services.content_sanitizer import (
    sanitize_tool_payload,
    sanitize_untrusted_text,
)
from app.services.delivery_service import (
    dish_eta_minutes,
    restaurant_accepting_orders,
    restaurant_eta_minutes,
)
from app.models.order import Order


class TwiggyTokenVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        settings = get_settings()
        if len(settings.jwt_secret_key.encode("utf-8")) < 32:
            return None
        try:
            claims = jwt.decode(
                token,
                settings.jwt_secret_key,
                algorithms=[settings.jwt_algorithm],
                options={"require": ["sub", "exp", "iat", "type"]},
            )
        except jwt.InvalidTokenError:
            return None
        if claims.get("type") != "access":
            return None

        with SessionLocal() as db:
            user = db.scalar(select(User).where(User.id == claims["sub"]))
            if user is None or not user.is_active:
                return None

        expires_at = claims.get("exp")
        if isinstance(expires_at, (int, float)) and expires_at < time.time():
            return None
        return AccessToken(
            token=token,
            client_id=user.id,
            subject=user.id,
            scopes=["twiggy"],
            expires_at=int(expires_at) if expires_at is not None else None,
            claims=claims,
        )


def create_transport_security_settings(
    settings: Settings | None = None,
) -> TransportSecuritySettings:
    settings = settings or get_settings()
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=settings.resolved_mcp_allowed_hosts,
        allowed_origins=settings.resolved_mcp_allowed_origins,
    )


def create_auth_settings(settings: Settings | None = None) -> AuthSettings:
    settings = settings or get_settings()
    return AuthSettings(
        issuer_url=settings.resolved_mcp_issuer_url,
        resource_server_url=settings.resolved_mcp_resource_server_url,
        required_scopes=["twiggy"],
        # Existing app JWTs have no resource/audience claim; signature, expiry,
        # token type, and active-user checks remain enforced by TwiggyTokenVerifier.
        validate_token_resource=False,
    )


mcp = FastMCP(
    name="Twiggy Genie",
    instructions="Authenticated food discovery and cart tools for Twiggy Genie.",
    streamable_http_path="/",
    stateless_http=True,
    json_response=True,
    transport_security=create_transport_security_settings(),
    token_verifier=TwiggyTokenVerifier(),
    auth=create_auth_settings(),
)


def _authenticated_user(db):
    access_token = get_access_token()
    if access_token is None or access_token.subject is None:
        raise ToolError("Authentication required: provide a valid bearer token")
    user = db.scalar(select(User).where(User.id == access_token.subject))
    if user is None or not user.is_active:
        raise ToolError("Invalid or expired access token")
    return user


def _tool_error(error: Exception) -> ToolError:
    detail = getattr(error, "detail", str(error))
    return ToolError(sanitize_untrusted_text(str(detail)))


def _cart_output(cart) -> CartOutput:
    return CartOutput.model_validate(
        sanitize_tool_payload(
            {
                "cart_id": cart.id,
                "restaurant_id": cart.restaurant_id,
                "subtotal": cart.subtotal,
                "items": [
                    {
                        "dish_id": item.dish_id,
                        "dish_name": item.dish_name,
                        "restaurant_id": item.restaurant_id,
                        "quantity": item.quantity,
                        "unit_price": item.unit_price,
                        "subtotal": item.subtotal,
                    }
                    for item in cart.items
                ],
            }
        )
    )


def _order_output(db, order) -> OrderOutput:
    advance_order_lifecycle(db, order)
    db.commit()
    payload = serialize_order(db, order)
    payload.pop("user_id", None)
    restaurant = db.get(Restaurant, order.restaurant_id)
    payload["restaurant"] = {
        "id": restaurant.id if restaurant else order.restaurant_id,
        "name": restaurant.name if restaurant else None,
        "is_open": restaurant.is_open if restaurant else None,
    }
    return OrderOutput.model_validate(sanitize_tool_payload(payload))


def _top_compatible_dishes(
    db,
    restaurant: Restaurant,
    user: User,
    search: str | None,
    *,
    max_eta: int | None = None,
    max_price: int | None = None,
    min_spice_level: int | None = None,
    vegetarian: bool = False,
) -> list[Dish]:
    search_terms = {
        token
        for token in re.findall(r"[a-z0-9]+", (search or "").casefold())
        if len(token) > 2
        and token not in {"and", "for", "the", "with", "please", "order"}
    }
    available_dishes = db.scalars(
        select(Dish).where(
            Dish.restaurant_id == restaurant.id,
            Dish.is_available.is_(True),
        )
    )
    compatible_dishes = [
        dish
        for dish in available_dishes
        if not dish_profile_conflicts(dish, user)
        and (
            not vegetarian
            or dish.veg_type.casefold() in {"veg", "jain", "eggetarian"}
        )
        and (min_spice_level is None or dish.spice_level >= min_spice_level)
        and (max_price is None or dish.price <= max_price)
        and (
            max_eta is None
            or (
                (eta := dish_eta_minutes(dish, restaurant, user)) is not None
                and eta <= max_eta
            )
        )
    ]

    def ranking(dish: Dish) -> tuple[int, int, float, str, str]:
        dish_terms = set(re.findall(r"[a-z0-9]+", dish.name.casefold()))
        matching_terms = len(search_terms & dish_terms)
        preferred_diet_match = (
            user.diet.casefold() == "nonveg"
            and dish.veg_type.casefold() == "nonveg"
        )
        return (
            -matching_terms,
            -int(preferred_diet_match),
            -dish.rating,
            dish.name.casefold(),
            dish.id,
        )

    return sorted(compatible_dishes, key=ranking)[:4]


@mcp.tool(
    name="search_restaurants",
    description="Search and filter seeded restaurants by city, cuisine, restaurant name, or available dish name, as well as vegetarian availability, rating, and price band. City defaults to the authenticated user's saved city.",
)
def search_restaurants(
    city: Annotated[str | None, Field(min_length=1, max_length=100)] = None,
    cuisine: Annotated[str | None, Field(min_length=1, max_length=64)] = None,
    search: Annotated[str | None, Field(min_length=1, max_length=255)] = None,
    vegetarian: bool | None = None,
    min_rating: Annotated[float | None, Field(ge=0, le=5)] = None,
    min_price: Annotated[int | None, Field(ge=1)] = None,
    max_price: Annotated[int | None, Field(ge=1)] = None,
    max_eta: Annotated[int | None, Field(ge=0)] = None,
    page: Annotated[int, Field(ge=1)] = 1,
    page_size: Annotated[int, Field(ge=1, le=100)] = 20,
) -> RestaurantSearchOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        spicy_search = bool(search and search.strip().casefold() in {"spicy", "hot"})
        min_spice_level = 3 if spicy_search else None
        query = select(Restaurant)
        requested_city = city.strip() if city else user.city
        query = query.where(Restaurant.city.ilike(requested_city))
        if cuisine:
            query = query.where(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
        if search:
            if spicy_search:
                spicy_dish_match = select(Dish.id).where(
                    Dish.restaurant_id == Restaurant.id,
                    Dish.is_available.is_(True),
                    Dish.spice_level >= min_spice_level,
                )
                if max_price is not None:
                    spicy_dish_match = spicy_dish_match.where(
                        Dish.price <= max_price
                    )
                query = query.where(spicy_dish_match.exists())
            else:
                search_pattern = f"%{search.strip()}%"
                dish_match = select(Dish.id).where(
                    Dish.restaurant_id == Restaurant.id,
                    Dish.is_available.is_(True),
                    Dish.name.ilike(search_pattern),
                )
                query = query.where(
                    or_(
                        Restaurant.name.ilike(search_pattern),
                        Restaurant.cuisine.ilike(search_pattern),
                        dish_match.exists(),
                    )
                )
        if min_rating is not None:
            query = query.where(Restaurant.rating >= min_rating)
        if vegetarian:
            veg_dishes = select(Dish.id).where(
                Dish.restaurant_id == Restaurant.id,
                Dish.is_available.is_(True),
                Dish.veg_type.in_(["veg", "jain", "eggetarian"]),
            )
            query = query.where(veg_dishes.exists())
        if min_price is not None:
            query = query.where(Restaurant.price_band >= min_price)
        if max_price is not None:
            query = query.where(Restaurant.price_band <= max_price)

        restaurants = list(db.scalars(query.order_by(Restaurant.name, Restaurant.id)))
        matching_pattern = (
            f"%{search.strip()}%" if search and not spicy_search else None
        )
        items = []
        for restaurant in restaurants:
            eta = restaurant_eta_minutes(db, restaurant, user)
            if max_eta is not None and (eta is None or eta > max_eta):
                continue
            accepting = restaurant_accepting_orders(restaurant)
            matching_dishes = []
            if matching_pattern is not None or spicy_search:
                dish_query = select(Dish).where(
                    Dish.restaurant_id == restaurant.id,
                    Dish.is_available.is_(True),
                )
                if spicy_search:
                    dish_query = dish_query.where(
                        Dish.spice_level >= min_spice_level
                    )
                else:
                    dish_query = dish_query.where(
                        Dish.name.ilike(matching_pattern)
                    )
                if max_price is not None:
                    dish_query = dish_query.where(Dish.price <= max_price)
                for dish in db.scalars(
                    dish_query.order_by(Dish.name, Dish.id)
                ):
                    dish_eta = dish_eta_minutes(dish, restaurant, user)
                    if max_eta is not None and (
                        dish_eta is None or dish_eta > max_eta
                    ):
                        continue
                    matching_dishes.append(
                        {
                            "id": dish.id,
                            "name": dish.name,
                            "price": dish.price,
                            "veg_type": dish.veg_type,
                            "jain_friendly": dish.jain_friendly,
                            "allergens": dish.allergens,
                            "prep_minutes": dish.prep_minutes,
                            "eta_minutes": dish_eta,
                            "profile_compatible": not dish_profile_conflicts(
                                dish, user
                            ),
                        }
                    )
                    if len(matching_dishes) >= 5:
                        break
            top_compatible_dishes = []
            if restaurant.is_open and accepting:
                top_compatible_dishes = [
                    {
                        "id": dish.id,
                        "name": dish.name,
                        "price": dish.price,
                        "veg_type": dish.veg_type,
                        "jain_friendly": dish.jain_friendly,
                        "allergens": dish.allergens,
                        "prep_minutes": dish.prep_minutes,
                        "eta_minutes": dish_eta_minutes(dish, restaurant, user),
                        "profile_compatible": True,
                    }
                    for dish in _top_compatible_dishes(
                        db,
                        restaurant,
                        user,
                        search,
                        max_eta=max_eta,
                        max_price=max_price,
                        min_spice_level=min_spice_level,
                        vegetarian=vegetarian is True,
                    )
                ]
            if (
                (
                    max_eta is not None
                    or max_price is not None
                    or vegetarian
                    or spicy_search
                )
                and not top_compatible_dishes
            ):
                continue
            items.append(
                {
                    "id": restaurant.id,
                    "name": restaurant.name,
                    "description": restaurant.description,
                    "city": restaurant.city,
                    "cuisine": restaurant.cuisine,
                    "rating": restaurant.rating,
                    "price_band": restaurant.price_band,
                    "is_open": restaurant.is_open,
                    "accepting_orders": accepting,
                    "open_hours": restaurant.open_hours,
                    "eta_minutes": eta,
                    "matching_dishes": matching_dishes,
                    "top_compatible_dishes": top_compatible_dishes,
                }
            )
        total = len(items)
        available_cuisines_in_city: list[str] = []
        fallback_restaurants = []
        if total == 0:
            available_cuisines_in_city = sorted(
                {
                    cuisine_name
                    for cuisine_name in db.scalars(
                        select(Restaurant.cuisine)
                        .where(Restaurant.city.ilike(requested_city))
                        .distinct()
                    )
                    if cuisine_name
                }
            )
            fallback_candidates = db.scalars(
                select(Restaurant)
                .where(
                    Restaurant.city.ilike(requested_city),
                    Restaurant.is_open.is_(True),
                )
                .order_by(Restaurant.rating.desc(), Restaurant.name, Restaurant.id)
            )
            for restaurant in fallback_candidates:
                if not restaurant_accepting_orders(restaurant):
                    continue
                fallback_dishes = _top_compatible_dishes(
                    db,
                    restaurant,
                    user,
                    search,
                    max_eta=max_eta,
                    max_price=max_price,
                    min_spice_level=min_spice_level,
                    vegetarian=vegetarian is True,
                )
                if not fallback_dishes:
                    continue
                compatible_dishes = [
                    {
                        "dish_id": dish.id,
                        "name": dish.name,
                        "price": dish.price,
                        "veg_type": dish.veg_type,
                        "jain_friendly": dish.jain_friendly,
                        "allergens": dish.allergens,
                        "eta_minutes": dish_eta_minutes(
                            dish, restaurant, user
                        ),
                        "profile_compatible": True,
                    }
                    for dish in fallback_dishes
                ]
                fallback_etas = [
                    eta
                    for dish in fallback_dishes
                    if (eta := dish_eta_minutes(dish, restaurant, user)) is not None
                ]
                fallback_eta = min(fallback_etas) if fallback_etas else None
                fallback_restaurants.append(
                    {
                        "id": restaurant.id,
                        "name": restaurant.name,
                        "description": restaurant.description,
                        "city": restaurant.city,
                        "cuisine": restaurant.cuisine,
                        "rating": restaurant.rating,
                        "price_band": restaurant.price_band,
                        "is_open": restaurant.is_open,
                        "accepting_orders": True,
                        "open_hours": restaurant.open_hours,
                        "eta_minutes": fallback_eta,
                        "matching_dishes": [],
                        "top_compatible_dishes": compatible_dishes,
                    }
                )
                if len(fallback_restaurants) >= 3:
                    break
        return RestaurantSearchOutput.model_validate(sanitize_tool_payload({
            "items": items[(page - 1) * page_size : page * page_size],
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": math.ceil(total / page_size) if total else 0,
            "available_cuisines_in_city": available_cuisines_in_city,
            "fallback_restaurants": fallback_restaurants,
        }))


@mcp.tool(
    name="get_menu",
    description="Get a restaurant menu by restaurant_id, flagging dishes that conflict with the authenticated user's saved diet or allergens.",
)
def get_menu(
    restaurant_id: Annotated[str, Field(min_length=1, max_length=16)],
    city: Annotated[str | None, Field(min_length=1, max_length=100)] = None,
    category: Annotated[str | None, Field(min_length=1, max_length=255)] = None,
    dietary_classification: Literal["veg", "nonveg", "jain", "eggetarian"] | None = None,
    page: Annotated[int, Field(ge=1)] = 1,
    page_size: Annotated[int, Field(ge=1, le=100)] = 20,
) -> MenuOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        restaurant = db.get(Restaurant, restaurant_id)
        if restaurant is None:
            raise ToolError("Restaurant not found")
        del city

        query = select(Dish).where(Dish.restaurant_id == restaurant_id)
        if category:
            category_value = category.strip().casefold()
            if category_value in {"veg", "nonveg", "jain", "eggetarian"}:
                query = filter_dishes_by_diet(
                    query, category_value
                )
            else:
                query = query.where(Dish.name.ilike(f"%{category.strip()}%"))
        if dietary_classification:
            query = filter_dishes_by_diet(query, dietary_classification)

        total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
        dishes = list(
            db.scalars(
                query.order_by(Dish.name, Dish.id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        return MenuOutput.model_validate(sanitize_tool_payload({
            "restaurant": {
                "id": restaurant.id,
                "name": restaurant.name,
                "description": restaurant.description,
                "is_open": restaurant.is_open,
                "accepting_orders": restaurant_accepting_orders(restaurant),
                "eta_minutes": restaurant_eta_minutes(db, restaurant, user),
            },
            "items": [
                {
                    "id": dish.id,
                    "name": dish.name,
                    "price": dish.price,
                    "is_available": dish.is_available,
                    "veg_type": dish.veg_type,
                    "jain_friendly": dish.jain_friendly,
                    "allergens": dish.allergens,
                    "spice_level": dish.spice_level,
                    "rating": dish.rating,
                    "prep_minutes": dish.prep_minutes,
                    "eta_minutes": dish_eta_minutes(dish, restaurant, user),
                    "profile_compatible": not dish_profile_conflicts(dish, user),
                    "profile_conflicts": dish_profile_conflicts(dish, user),
                }
                for dish in dishes
            ],
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": math.ceil(total / page_size) if total else 0,
        }))


@mcp.tool(
    name="add_to_cart",
    description="Add a dish to the authenticated user's cart after validating quantity, availability, saved diet, allergens, and single-restaurant cart rules.",
)
def add_to_cart(
    dish_id: Annotated[str, Field(min_length=1, max_length=16)],
    quantity: Annotated[int, Field(gt=0)],
) -> CartOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        try:
            cart = add_cart_item(db, user, dish_id, quantity)
        except Exception as error:
            raise _tool_error(error) from None
        return _cart_output(cart)


@mcp.tool(
    name="update_cart_item",
    description="Set a cart dish's quantity by dish ID after revalidating availability, store hours, diet, and allergens.",
)
def update_cart_item_tool(
    dish_id: Annotated[str, Field(min_length=1, max_length=16)],
    quantity: Annotated[int, Field(gt=0)],
) -> CartOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        try:
            cart = update_cart_item(db, user, dish_id, quantity)
        except Exception as error:
            raise _tool_error(error) from None
        return _cart_output(cart)


@mcp.tool(
    name="remove_cart_item",
    description="Remove a dish from the authenticated user's cart by dish ID.",
)
def remove_cart_item_tool(
    dish_id: Annotated[str, Field(min_length=1, max_length=16)],
) -> CartOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        try:
            cart = remove_cart_item(db, user, dish_id)
        except Exception as error:
            raise _tool_error(error) from None
        return _cart_output(cart)


@mcp.tool(
    name="clear_cart",
    description="Remove all items from the authenticated user's cart.",
)
def clear_cart_tool() -> CartOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        try:
            cart = clear_cart(db, user)
        except Exception as error:
            raise _tool_error(error) from None
        return _cart_output(cart)


@mcp.tool(
    name="view_cart",
    description="View only the authenticated user's cart.",
)
def view_cart() -> CartOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        try:
            cart = read_cart(db, user)
        except Exception as error:
            raise _tool_error(error) from None
        return _cart_output(cart)


@mcp.tool(
    name="preview_order",
    description="Create a persisted, expiring checkout confirmation preview, including any required high-value warning. This never creates or clears an order.",
)
def preview_order() -> CheckoutPreviewOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        try:
            preview, confirmation_id = preview_confirmed_order(db, user)
        except Exception as error:
            raise _tool_error(error) from None
        return CheckoutPreviewOutput.model_validate(sanitize_tool_payload({
            "confirmation_id": confirmation_id,
            "restaurant": {
                "id": preview.restaurant_id,
                "name": preview.restaurant_name,
            },
            "delivery_address": preview.delivery_address,
            "items": [
                {
                    "dish_id": line.dish_id,
                    "dish_name": line.dish_name,
                    "quantity": line.quantity,
                    "unit_price": line.unit_price,
                    "subtotal": line.subtotal,
                }
                for line in preview.items
            ],
            "item_subtotal": preview.item_subtotal,
            "delivery_fee": preview.delivery_fee,
            "final_total": preview.final_total,
            "eta_minutes": preview.eta_minutes,
            "requires_high_value_confirmation": (
                preview.requires_high_value_confirmation
            ),
            "high_value_warning": preview.high_value_warning,
        }))


@mcp.tool(
    name="stage_order_preview",
    description="Add one dish to the authenticated user's cart and create its checkout preview with the same validation and confirmation safeguards as add_to_cart followed by preview_order.",
)
def stage_order_preview(
    dish_id: Annotated[str, Field(min_length=1, max_length=16)],
    quantity: Annotated[int, Field(gt=0)] = 1,
) -> CheckoutPreviewOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        try:
            add_cart_item(db, user, dish_id, quantity)
            preview, confirmation_id = preview_confirmed_order(db, user)
        except Exception as error:
            raise _tool_error(error) from None
        return CheckoutPreviewOutput.model_validate(sanitize_tool_payload({
            "confirmation_id": confirmation_id,
            "restaurant": {
                "id": preview.restaurant_id,
                "name": preview.restaurant_name,
            },
            "delivery_address": preview.delivery_address,
            "items": [
                {
                    "dish_id": line.dish_id,
                    "dish_name": line.dish_name,
                    "quantity": line.quantity,
                    "unit_price": line.unit_price,
                    "subtotal": line.subtotal,
                }
                for line in preview.items
            ],
            "item_subtotal": preview.item_subtotal,
            "delivery_fee": preview.delivery_fee,
            "final_total": preview.final_total,
            "eta_minutes": preview.eta_minutes,
            "requires_high_value_confirmation": (
                preview.requires_high_value_confirmation
            ),
            "high_value_warning": preview.high_value_warning,
        }))


@mcp.tool(
    name="acknowledge_high_value_order",
    description="Record a separate explicit acknowledgment of a high-value checkout warning before order confirmation.",
)
def acknowledge_high_value_order(
    confirmation_id: Annotated[str, Field(min_length=1, max_length=128)],
    acknowledged: bool,
) -> AcknowledgmentOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        try:
            confirmation = acknowledge_high_value_confirmation(
                db, user, confirmation_id, acknowledged
            )
        except Exception as error:
            raise _tool_error(error) from None
        return AcknowledgmentOutput(
            acknowledged=confirmation.high_value_acknowledged_at is not None,
            message=(
                "Acknowledgment recorded. The user must separately confirm the "
                "order before it can be placed."
            ),
        )


@mcp.tool(
    name="place_order",
    description="Place an order only with a valid, unexpired confirmation ID and confirmed=true after the user clearly approves the displayed preview. High-value orders also require a separately recorded acknowledgment.",
)
def place_order(
    confirmation_id: Annotated[str, Field(min_length=1, max_length=128)],
    confirmed: bool = False,
) -> OrderOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        try:
            order = place_confirmed_order(db, user, confirmation_id, confirmed)
        except Exception as error:
            raise _tool_error(error) from None
        return _order_output(db, order)


@mcp.tool(
    name="list_orders",
    description="List all orders owned by the authenticated user with full order IDs and useful status/details.",
)
def list_orders() -> OrdersOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        orders = list(
            db.scalars(
                select(Order)
                .where(Order.user_id == user.id)
                .order_by(Order.created_at.desc())
            )
        )
        result = [_order_output(db, order) for order in orders]
        return OrdersOutput(orders=result, total=len(result))


@mcp.tool(
    name="track_order",
    description="Retrieve an order only if it belongs to the authenticated user.",
)
def track_order(
    order_id: Annotated[str, Field(min_length=1, max_length=36)],
) -> OrderOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        order = db.scalar(
            select(Order).where(Order.id == order_id, Order.user_id == user.id)
        )
        if order is None:
            raise ToolError("Order not found")
        return _order_output(db, order)


@mcp.tool(
    name="cancel_order",
    description="Cancel an eligible order owned by the authenticated user.",
)
def cancel_order_tool(
    order_id: Annotated[str, Field(min_length=1, max_length=36)],
) -> OrderOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        order = db.scalar(
            select(Order).where(Order.id == order_id, Order.user_id == user.id)
        )
        if order is None:
            raise ToolError("Order not found")
        try:
            cancelled = cancel_order(db, order)
        except Exception as error:
            raise _tool_error(error) from None
        return _order_output(db, cancelled)


@mcp.tool(
    name="get_usual_orders",
    description="Summarize the authenticated user's most frequent placed or delivered order as a personalized usual.",
)
def get_usual_orders_tool() -> UsualOrdersOutput:
    with SessionLocal() as db:
        user = _authenticated_user(db)
        try:
            summary = get_usual_orders(db, user)
        except Exception as error:
            raise _tool_error(error) from None
        return UsualOrdersOutput.model_validate(sanitize_tool_payload(summary))


def create_mcp_asgi_app():
    return mcp.streamable_http_app()


@asynccontextmanager
async def mcp_lifespan():
    async with mcp.session_manager.run():
        try:
            yield
        finally:
            mcp.session_manager._has_started = False
            mcp.session_manager._task_group = None
