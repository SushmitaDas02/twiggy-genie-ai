from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.cart import Cart, CartItem
from app.models.dish import Dish
from app.models.order import Order, OrderItem
from app.models.restaurant import Restaurant
from app.models.user import User
from app.schemas.commerce import (
    OrderItemRead,
    OrderLifecycleRead,
    OrderLifecycleStageRead,
    OrderListResponse,
    OrderPreviewItem,
    OrderPreviewRestaurantGroup,
    OrderPreviewRead,
    OrderRead,
    OrderRestaurantGroupRead,
    OrderStatus,
    OrderStatusRead,
)
from app.services.errors import CommerceError
from app.services.dietary_rules import (
    load_current_dietary_profile,
    validate_cart_items_for_user,
)


LIFECYCLE = (
    OrderStatus.PLACED,
    OrderStatus.ACCEPTED,
    OrderStatus.PREPARING,
    OrderStatus.OUT_FOR_DELIVERY,
    OrderStatus.DELIVERED,
)
LIFECYCLE_STAGE_DETAILS = (
    (
        OrderStatus.PLACED,
        "Order placed",
        "We received your order.",
        "created_at",
    ),
    (
        OrderStatus.ACCEPTED,
        "Restaurant accepted",
        "The restaurant accepted your order.",
        "accepted_at",
    ),
    (
        OrderStatus.PREPARING,
        "Preparing",
        "The restaurant is preparing your food.",
        "preparing_at",
    ),
    (
        OrderStatus.OUT_FOR_DELIVERY,
        "Out for delivery",
        "Your order is on its way.",
        "out_for_delivery_at",
    ),
    (
        OrderStatus.DELIVERED,
        "Delivered",
        "Your order has been delivered.",
        "delivered_at",
    ),
)
STATUS_DESCRIPTIONS = {
    OrderStatus.PLACED: "Your order is waiting for restaurant acceptance.",
    OrderStatus.ACCEPTED: "The restaurant is getting your meal ready.",
    OrderStatus.PREPARING: "Your meal is being prepared now.",
    OrderStatus.OUT_FOR_DELIVERY: "A delivery partner is bringing your order.",
    OrderStatus.DELIVERED: "Your order is complete.",
    OrderStatus.CANCELLED: "This order was cancelled.",
}
LIFECYCLE_TIMESTAMP_FIELDS = {
    OrderStatus.ACCEPTED: "accepted_at",
    OrderStatus.PREPARING: "preparing_at",
    OrderStatus.OUT_FOR_DELIVERY: "out_for_delivery_at",
    OrderStatus.DELIVERED: "delivered_at",
}
CANCELABLE_STATUSES = {
    OrderStatus.PLACED,
    OrderStatus.ACCEPTED,
    OrderStatus.PREPARING,
}


def _order_query():
    return select(Order).options(
        joinedload(Order.restaurant),
        selectinload(Order.items),
    )


def _cart_query(for_update: bool = False):
    query = select(Cart).options(
        joinedload(Cart.restaurant),
        selectinload(Cart.items).joinedload(CartItem.dish).joinedload(Dish.restaurant),
    )
    return query.with_for_update() if for_update else query


def _order_lifecycle(order: Order) -> OrderLifecycleRead:
    current = OrderStatus(order.status)
    if current == OrderStatus.CANCELLED:
        reached_index = max(
            (
                index
                for index, (_, _, _, timestamp_field) in enumerate(
                    LIFECYCLE_STAGE_DETAILS
                )
                if index == 0
                or getattr(order, timestamp_field) is not None
            ),
            default=0,
        )
    else:
        reached_index = LIFECYCLE.index(current)

    stages = []
    for index, (status, title, description, timestamp_field) in enumerate(
        LIFECYCLE_STAGE_DETAILS
    ):
        occurred_at = getattr(order, timestamp_field)
        if (
            occurred_at is None
            and current not in {OrderStatus.PLACED, OrderStatus.CANCELLED}
            and current == status
        ):
            # Before stage timestamps existed, updated_at recorded the latest
            # status transition; retain that known time for the current stage.
            occurred_at = order.updated_at
        stages.append(
            OrderLifecycleStageRead(
                status=status,
                title=title,
                description=description,
                occurred_at=occurred_at,
                is_completed=(
                    index < reached_index
                    or current == OrderStatus.DELIVERED
                    or (
                        current == OrderStatus.CANCELLED
                        and status == OrderStatus.PLACED
                    )
                ),
                is_current=current == status,
            )
        )

    next_expected_stage = None
    if current not in {OrderStatus.CANCELLED, OrderStatus.DELIVERED}:
        current_index = LIFECYCLE.index(current)
        next_expected_stage = LIFECYCLE[current_index + 1]

    return OrderLifecycleRead(
        current_status_description=STATUS_DESCRIPTIONS[current],
        stages=stages,
        completed_stages=[stage for stage in stages if stage.is_completed],
        next_expected_stage=next_expected_stage,
        is_delivered=current == OrderStatus.DELIVERED,
        is_cancelled=current == OrderStatus.CANCELLED,
    )


def _order_to_schema(order: Order) -> OrderRead:
    grouped_items: dict[tuple[str, str], list[OrderItemRead]] = {}
    for item in sorted(
        order.items,
        key=lambda item: (item.restaurant_id, item.dish_id or "", item.name),
    ):
        grouped_items.setdefault(
            (item.restaurant_id, item.restaurant_name),
            [],
        ).append(
            OrderItemRead(
                dish_id=item.dish_id,
                restaurant_id=item.restaurant_id,
                restaurant_name=item.restaurant_name,
                name=item.name,
                price=item.price,
                quantity=item.quantity,
                subtotal=item.subtotal,
            )
        )
    restaurant_groups = [
        OrderRestaurantGroupRead(
            restaurant_id=restaurant_id,
            restaurant_name=restaurant_name,
            status=OrderStatus(order.status),
            items=items,
            subtotal=sum(item.subtotal for item in items),
        )
        for (restaurant_id, restaurant_name), items in sorted(grouped_items.items())
    ]
    primary_group = next(
        (
            group
            for group in restaurant_groups
            if group.restaurant_id == order.restaurant_id
        ),
        restaurant_groups[0] if restaurant_groups else None,
    )
    return OrderRead(
        id=order.id,
        user_id=order.user_id,
        restaurant_id=order.restaurant_id,
        restaurant_name=(
            primary_group.restaurant_name
            if primary_group
            else order.restaurant.name
        ),
        status=OrderStatus(order.status),
        lifecycle=_order_lifecycle(order),
        item_subtotal=order.item_subtotal,
        delivery_fee=order.delivery_fee,
        final_total=order.final_total,
        delivery_address=order.delivery_address,
        created_at=order.created_at,
        updated_at=order.updated_at,
        items=[item for group in restaurant_groups for item in group.items],
        restaurant_groups=restaurant_groups,
    )


def _validate_cart(
    db: Session,
    cart: Cart | None,
    *,
    user_id: str,
) -> tuple[Cart, int]:
    if cart is None or not cart.items:
        raise CommerceError(400, "Cart is empty")

    user = load_current_dietary_profile(db, user_id)
    validate_cart_items_for_user(user, cart.items, db=db)
    item_subtotal = 0
    for item in cart.items:
        if not item.dish.restaurant.is_open:
            raise CommerceError(409, "One or more restaurants are closed")
        item_subtotal += item.dish.price * item.quantity
    return cart, item_subtotal


def _primary_restaurant(cart: Cart) -> Restaurant:
    restaurants = {
        item.dish.restaurant_id: item.dish.restaurant
        for item in cart.items
    }
    if cart.restaurant_id in restaurants:
        return restaurants[cart.restaurant_id]
    return restaurants[sorted(restaurants)[0]]


def _preview_groups(cart: Cart) -> list[OrderPreviewRestaurantGroup]:
    grouped_items: dict[str, list[OrderPreviewItem]] = {}
    restaurant_names: dict[str, str] = {}
    for item in sorted(
        cart.items,
        key=lambda item: (item.dish.restaurant_id, item.dish_id),
    ):
        restaurant = item.dish.restaurant
        grouped_items.setdefault(restaurant.id, []).append(
            OrderPreviewItem(
                dish_id=item.dish_id,
                restaurant_id=restaurant.id,
                restaurant_name=restaurant.name,
                name=item.dish.name,
                price=item.dish.price,
                quantity=item.quantity,
                subtotal=item.dish.price * item.quantity,
            )
        )
        restaurant_names[restaurant.id] = restaurant.name
    return [
        OrderPreviewRestaurantGroup(
            restaurant_id=restaurant_id,
            restaurant_name=restaurant_names[restaurant_id],
            items=items,
            subtotal=sum(item.subtotal for item in items),
        )
        for restaurant_id, items in sorted(grouped_items.items())
    ]


def _load_cart(db: Session, user_id: str, *, for_update: bool) -> Cart | None:
    return db.scalar(_cart_query(for_update).where(Cart.user_id == user_id))


def _address_for(user: User, address: str | None) -> str:
    selected = address.strip() if address is not None else user.address.strip()
    if not selected:
        raise CommerceError(422, "Delivery address cannot be empty")
    return selected


def _commit(db: Session) -> None:
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise CommerceError(500, "Could not complete order operation") from exc


def stamp_order_placement(order: Order) -> datetime:
    placed_at = datetime.now(UTC)
    order.created_at = placed_at
    order.updated_at = placed_at
    return placed_at


def preview_order(
    db: Session,
    *,
    user: User,
    address: str | None,
    for_update: bool = False,
    requested_max_total: int | None = None,
) -> OrderPreviewRead:
    cart, item_subtotal = _validate_cart(
        db,
        _load_cart(db, user.id, for_update=for_update),
        user_id=user.id,
    )
    groups = _preview_groups(cart)
    primary_group = next(
        (
            group
            for group in groups
            if group.restaurant_id == cart.restaurant_id
        ),
        groups[0],
    )

    return OrderPreviewRead(
        restaurant_id=primary_group.restaurant_id,
        restaurant_name=primary_group.restaurant_name,
        delivery_address=_address_for(user, address),
        items=[item for group in groups for item in group.items],
        restaurant_groups=groups,
        item_subtotal=item_subtotal,
        delivery_fee=0,
        final_total=item_subtotal,
        fees=0,
        taxes=0,
        profile_budget=user.default_budget,
        requested_max_total=requested_max_total,
        within_budget=item_subtotal <= user.default_budget,
        within_requested_cap=(
            requested_max_total is None or item_subtotal <= requested_max_total
        ),
        budget_delta=item_subtotal - user.default_budget,
    )


def place_order(
    db: Session,
    *,
    user: User,
    address: str | None,
    commit: bool = True,
) -> OrderRead:
    cart, item_subtotal = _validate_cart(
        db,
        _load_cart(db, user.id, for_update=True),
        user_id=user.id,
    )
    primary_restaurant = _primary_restaurant(cart)

    db.scalars(
        select(CartItem)
        .where(CartItem.cart_id == cart.id)
        .with_for_update()
    ).all()

    order_items = []
    for item in sorted(
        cart.items,
        key=lambda cart_item: (cart_item.dish.restaurant_id, cart_item.dish_id),
    ):
        order_items.append(
            OrderItem(
                dish_id=item.dish_id,
                restaurant_id=item.dish.restaurant_id,
                restaurant_name=item.dish.restaurant.name,
                name=item.dish.name,
                price=item.dish.price,
                quantity=item.quantity,
                subtotal=item.dish.price * item.quantity,
            )
        )
    order = Order(
        id=str(uuid4()),
        user_id=user.id,
        restaurant_id=primary_restaurant.id,
        status=OrderStatus.PLACED.value,
        item_subtotal=item_subtotal,
        delivery_fee=0,
        final_total=item_subtotal,
        delivery_address=_address_for(user, address),
        restaurant=primary_restaurant,
        items=order_items,
    )
    db.add(order)
    db.flush()

    for item in cart.items:
        db.delete(item)
    cart.restaurant_id = None

    stamp_order_placement(order)
    if commit:
        _commit(db)
    else:
        db.flush()
    return _order_to_schema(order)


def list_orders(db: Session, *, user_id: str) -> OrderListResponse:
    orders = db.scalars(
        _order_query()
        .where(Order.user_id == user_id)
        .order_by(Order.created_at.desc(), Order.id.desc())
    ).all()
    return OrderListResponse(
        items=[_order_to_schema(order) for order in orders],
        total=len(orders),
    )


def get_order(db: Session, *, user_id: str, order_id: str) -> OrderRead:
    order = db.scalar(
        _order_query().where(
            Order.id == order_id,
            Order.user_id == user_id,
        )
    )
    if order is None:
        raise CommerceError(404, "Order not found")
    return _order_to_schema(order)


def track_order(db: Session, *, user_id: str, order_id: str) -> OrderStatusRead:
    order = db.scalar(
        _order_query().where(
            Order.id == order_id,
            Order.user_id == user_id,
        )
    )
    if order is None:
        raise CommerceError(404, "Order not found")
    return OrderStatusRead(
        order_id=order.id,
        status=OrderStatus(order.status),
        updated_at=order.updated_at,
        lifecycle=_order_lifecycle(order),
    )


def transition_order_status(
    db: Session,
    *,
    order: Order,
    next_status: OrderStatus,
) -> OrderRead:
    current = OrderStatus(order.status)
    if current == OrderStatus.CANCELLED or current == OrderStatus.DELIVERED:
        raise CommerceError(409, f"Order cannot transition from {current.value}")
    try:
        current_index = LIFECYCLE.index(current)
        expected = LIFECYCLE[current_index + 1]
    except (ValueError, IndexError):
        raise CommerceError(409, f"Order cannot transition from {current.value}") from None
    if next_status != expected:
        raise CommerceError(
            409,
            f"Invalid status transition from {current.value} to {next_status.value}",
        )

    timestamp_field = LIFECYCLE_TIMESTAMP_FIELDS[next_status]
    timestamp_column = getattr(Order, timestamp_field)
    transitioned_at = datetime.now(UTC)
    result = db.execute(
        update(Order)
        .where(
            Order.id == order.id,
            Order.status == current.value,
            timestamp_column.is_(None),
        )
        .values(
            status=next_status.value,
            **{
                timestamp_field: transitioned_at,
                "updated_at": transitioned_at,
            },
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        raise CommerceError(409, "Order status changed before transition")
    _commit(db)
    db.refresh(order)
    return _order_to_schema(order)


def cancel_order(
    db: Session,
    *,
    user_id: str,
    order_id: str,
) -> OrderRead:
    order = db.scalar(
        _order_query().where(
            Order.id == order_id,
            Order.user_id == user_id,
        ).with_for_update()
    )
    if order is None:
        raise CommerceError(404, "Order not found")
    current = OrderStatus(order.status)
    if current not in CANCELABLE_STATUSES:
        raise CommerceError(409, f"Order in {current.value} status cannot be cancelled")

    order.status = OrderStatus.CANCELLED.value
    _commit(db)
    refreshed = db.scalar(
        _order_query().where(
            Order.id == order.id,
            Order.user_id == user_id,
        )
    )
    if refreshed is None:
        raise CommerceError(500, "Could not load cancelled order")
    return _order_to_schema(refreshed)
