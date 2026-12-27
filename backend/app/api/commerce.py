import math
import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import get_current_user, get_optional_current_user
from app.database import get_db
from app.models.dish import Dish
from app.models.order import Order
from app.models.restaurant import Restaurant
from app.models.user import User
from app.schemas.commerce import (
    CartItemQuantity,
    CartItemWrite,
    CartRead,
    CheckoutPreview,
    CheckoutRequest,
    DishRead,
    HighValueAcknowledgmentRequest,
    OrderRead,
    PaginatedDishes,
    PaginatedRestaurants,
    RestaurantRead,
)
from app.schemas.mcp import UsualOrdersOutput
from app.services.commerce_service import (
    add_cart_item,
    acknowledge_high_value_confirmation,
    advance_order_lifecycle,
    advance_orders_lifecycle,
    cancel_order,
    clear_cart,
    filter_dishes_by_diet,
    get_usual_orders,
    preview_confirmed_order,
    read_cart,
    remove_cart_item,
    serialize_order,
    update_cart_item,
)
from app.services.delivery_service import (
    dish_eta_minutes,
    restaurant_accepting_orders,
    restaurant_eta_minutes_bulk,
    restaurant_eta_minutes,
)


router = APIRouter(prefix="/api", tags=["commerce"])


@router.get("/restaurants", response_model=PaginatedRestaurants)
def list_restaurants(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
    search: str | None = Query(default=None, min_length=1),
    city: str | None = None,
    cuisine: str | None = None,
    rating: float | None = Query(default=None, ge=0, le=5),
    vegetarian: bool | None = None,
    min_price: int | None = Query(default=None, ge=1),
    max_price: int | None = Query(default=None, ge=1),
    max_eta: int | None = Query(default=None, ge=0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> PaginatedRestaurants:
    query = select(Restaurant)
    if city is None and user is not None:
        city = user.city
    if search:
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
    if city:
        query = query.where(Restaurant.city.ilike(city.strip()))
    if cuisine:
        query = query.where(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if rating is not None:
        query = query.where(Restaurant.rating >= rating)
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
    eta_by_restaurant = restaurant_eta_minutes_bulk(db, restaurants, user)
    enriched = []
    for restaurant in restaurants:
        eta = eta_by_restaurant[restaurant.id]
        if max_eta is not None and (eta is None or eta > max_eta):
            continue
        enriched.append(
            RestaurantRead.model_validate(restaurant).model_copy(
                update={
                    "eta_minutes": eta,
                    "accepting_orders": restaurant_accepting_orders(restaurant),
                }
            )
        )
    total = len(enriched)
    return PaginatedRestaurants(
        items=enriched[(page - 1) * page_size : page * page_size],
        page=page,
        page_size=page_size,
        total=total,
        pages=math.ceil(total / page_size) if total else 0,
    )


@router.get("/restaurants/{restaurant_id}", response_model=RestaurantRead)
def restaurant_detail(
    restaurant_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
) -> RestaurantRead:
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    return RestaurantRead.model_validate(restaurant).model_copy(
        update={
            "eta_minutes": restaurant_eta_minutes(db, restaurant, user),
            "accepting_orders": restaurant_accepting_orders(restaurant),
        }
    )


@router.get("/restaurants/{restaurant_id}/menu", response_model=PaginatedDishes)
def restaurant_menu(
    restaurant_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
    category: str | None = None,
    veg_type: str | None = Query(default=None, pattern="^(veg|nonveg|jain|eggetarian)$"),
    vegetarian: bool | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> PaginatedDishes:
    if db.get(Restaurant, restaurant_id) is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    query = select(Dish).where(Dish.restaurant_id == restaurant_id)
    if category:
        category_value = category.strip().casefold()
        if category_value in {"veg", "nonveg", "jain", "eggetarian"}:
            query = filter_dishes_by_diet(
                query, category_value
            )
        else:
            query = query.where(Dish.name.ilike(f"%{category.strip()}%"))
    if veg_type:
        query = filter_dishes_by_diet(
            query, veg_type, nonveg_all=True
        )
    if vegetarian:
        query = query.where(Dish.veg_type.in_(["veg", "jain", "eggetarian"]))

    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    dishes = list(
        db.scalars(query.order_by(Dish.name, Dish.id).offset((page - 1) * page_size).limit(page_size))
    )
    restaurant = db.get(Restaurant, restaurant_id)
    return PaginatedDishes(
        items=[
            DishRead.model_validate(dish).model_copy(
                update={"eta_minutes": dish_eta_minutes(dish, restaurant, user)}
            )
            for dish in dishes
        ],
        page=page,
        page_size=page_size,
        total=total,
        pages=math.ceil(total / page_size) if total else 0,
    )


@router.get("/restaurants/{restaurant_id}/menu/{dish_id}", response_model=DishRead)
def dish_detail(
    restaurant_id: str,
    dish_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_current_user),
) -> DishRead:
    dish = db.scalar(
        select(Dish).where(Dish.id == dish_id, Dish.restaurant_id == restaurant_id)
    )
    if dish is None:
        raise HTTPException(status_code=404, detail="Dish not found for this restaurant")
    restaurant = db.get(Restaurant, restaurant_id)
    return DishRead.model_validate(dish).model_copy(
        update={"eta_minutes": dish_eta_minutes(dish, restaurant, user)}
    )


@router.get("/cart", response_model=CartRead)
def view_cart(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CartRead:
    return read_cart(db, user)


@router.post("/cart/items", response_model=CartRead)
def add_item(
    payload: CartItemWrite,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CartRead:
    return add_cart_item(db, user, payload.dish_id, payload.quantity)


@router.put("/cart/items/{item_id}", response_model=CartRead)
def update_item(
    item_id: str,
    payload: CartItemQuantity,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CartRead:
    return update_cart_item(db, user, item_id, payload.quantity)


@router.patch("/cart/items/{item_id}", response_model=CartRead)
def patch_item(
    item_id: str,
    payload: CartItemQuantity,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CartRead:
    return update_cart_item(db, user, item_id, payload.quantity)


@router.delete("/cart/items/{item_id}", response_model=CartRead)
def remove_item(
    item_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CartRead:
    return remove_cart_item(db, user, item_id)


@router.delete("/cart", response_model=CartRead)
def clear_user_cart(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CartRead:
    return clear_cart(db, user)


@router.post("/orders/preview", response_model=CheckoutPreview)
def preview_checkout(
    payload: CheckoutRequest = CheckoutRequest(),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CheckoutPreview:
    preview, confirmation_id = preview_confirmed_order(
        db, user, payload.delivery_address
    )
    preview.confirmation_id = confirmation_id
    return preview


@router.post("/orders", response_model=OrderRead, status_code=status.HTTP_201_CREATED)
def create_order(
    payload: CheckoutRequest = CheckoutRequest(),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Order:
    from app.services.commerce_service import place_confirmed_order

    if not payload.confirmation_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A valid confirmation ID is required",
        )
    return place_confirmed_order(
        db,
        user,
        payload.confirmation_id,
        payload.confirmed,
    )


@router.post("/orders/acknowledge-high-value")
def acknowledge_high_value_order(
    payload: HighValueAcknowledgmentRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict[str, str | bool]:
    confirmation = acknowledge_high_value_confirmation(
        db,
        user,
        payload.confirmation_id,
        payload.acknowledged,
    )
    return {
        "acknowledged": confirmation.high_value_acknowledged_at is not None,
        "message": "Acknowledgment recorded. Confirm the order separately to place it.",
    }


@router.get("/orders", response_model=list[OrderRead])
def list_orders(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[OrderRead]:
    orders = list(
        db.scalars(
            select(Order).where(Order.user_id == user.id).order_by(Order.created_at.desc())
        )
    )
    advance_orders_lifecycle(db, orders)
    return [OrderRead.model_validate(serialize_order(db, order)) for order in orders]


@router.get("/orders/usual", response_model=UsualOrdersOutput)
def usual_orders(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> UsualOrdersOutput:
    return UsualOrdersOutput.model_validate(get_usual_orders(db, user))


@router.get("/orders/{order_id}", response_model=OrderRead)
def get_order(
    order_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> OrderRead:
    order = db.get(Order, order_id)
    if order is None or order.user_id != user.id:
        raise HTTPException(status_code=404, detail="Order not found")
    advance_order_lifecycle(db, order)
    db.commit()
    return OrderRead.model_validate(serialize_order(db, order))


@router.get("/orders/{order_id}/status", response_model=OrderRead)
def track_order(
    order_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> OrderRead:
    order = db.get(Order, order_id)
    if order is None or order.user_id != user.id:
        raise HTTPException(status_code=404, detail="Order not found")
    advance_order_lifecycle(db, order)
    db.commit()
    return OrderRead.model_validate(serialize_order(db, order))


@router.get("/orders/{order_id}/events")
async def order_status_events(
    order_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    order = db.get(Order, order_id)
    if order is None or order.user_id != user.id:
        raise HTTPException(status_code=404, detail="Order not found")

    stream_session_factory = sessionmaker(
        bind=db.get_bind(), autoflush=False, expire_on_commit=False
    )

    async def event_stream():
        last_history_count = -1
        while True:
            with stream_session_factory() as stream_db:
                current_order = stream_db.get(Order, order_id)
                if current_order is None or current_order.user_id != user.id:
                    return
                advance_order_lifecycle(stream_db, current_order)
                stream_db.commit()
                payload = serialize_order(stream_db, current_order)
                history = payload["status_history"]
                if last_history_count == -1:
                    event = {
                        "order": payload,
                        "status": payload["status"],
                        "eta_minutes": payload["eta_minutes"],
                        "stage_history": history,
                    }
                    yield "event: order_status\n"
                    yield f"data: {json.dumps(event, default=str, ensure_ascii=False)}\n\n"
                    last_history_count = len(history)
                elif len(history) > last_history_count:
                    for entry in history[last_history_count:]:
                        event = {
                            "order": payload,
                            "status": entry["status"],
                            "changed_at": entry["changed_at"],
                            "eta_minutes": payload["eta_minutes"],
                            "stage_history": history,
                        }
                        yield "event: order_status\n"
                        yield f"data: {json.dumps(event, default=str, ensure_ascii=False)}\n\n"
                    last_history_count = len(history)
                if payload["status"] in {"DELIVERED", "CANCELLED"}:
                    return
            await asyncio.sleep(1)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/orders/{order_id}/cancel", response_model=OrderRead)
def cancel_user_order(
    order_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> OrderRead:
    order = db.get(Order, order_id)
    if order is None or order.user_id != user.id:
        raise HTTPException(status_code=404, detail="Order not found")
    if advance_order_lifecycle(db, order):
        db.commit()
    cancelled = cancel_order(db, order)
    return OrderRead.model_validate(serialize_order(db, cancelled))
