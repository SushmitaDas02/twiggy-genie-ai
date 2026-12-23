from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.cart import Cart, CartItem
from app.models.dish import Dish
from app.models.order import Order, OrderItem
from app.models.user import User
from app.schemas.commerce import (
    OrderItemRead,
    OrderListResponse,
    OrderPreviewItem,
    OrderPreviewRead,
    OrderRead,
    OrderStatus,
    OrderStatusRead,
)
from app.services.errors import CommerceError


LIFECYCLE = (
    OrderStatus.PLACED,
    OrderStatus.ACCEPTED,
    OrderStatus.PREPARING,
    OrderStatus.OUT_FOR_DELIVERY,
    OrderStatus.DELIVERED,
)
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


def _order_to_schema(order: Order) -> OrderRead:
    return OrderRead(
        id=order.id,
        user_id=order.user_id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant.name,
        status=OrderStatus(order.status),
        item_subtotal=order.item_subtotal,
        delivery_fee=order.delivery_fee,
        final_total=order.final_total,
        delivery_address=order.delivery_address,
        created_at=order.created_at,
        updated_at=order.updated_at,
        items=[
            OrderItemRead(
                dish_id=item.dish_id,
                name=item.name,
                price=item.price,
                quantity=item.quantity,
                subtotal=item.subtotal,
            )
            for item in sorted(order.items, key=lambda item: item.dish_id or "")
        ],
    )


def _validate_cart(cart: Cart | None) -> tuple[Cart, int]:
    if cart is None or not cart.items:
        raise CommerceError(400, "Cart is empty")
    if cart.restaurant_id is None or cart.restaurant is None:
        raise CommerceError(400, "Cart has no restaurant")
    if not cart.restaurant.is_open:
        raise CommerceError(409, "Restaurant is closed")

    item_subtotal = 0
    for item in cart.items:
        if item.dish.restaurant_id != cart.restaurant_id:
            raise CommerceError(409, "Cart contains dishes from another restaurant")
        if not item.dish.restaurant.is_open:
            raise CommerceError(409, "One or more dishes are unavailable")
        item_subtotal += item.dish.price * item.quantity
    return cart, item_subtotal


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


def preview_order(
    db: Session,
    *,
    user: User,
    address: str | None,
) -> OrderPreviewRead:
    cart, item_subtotal = _validate_cart(_load_cart(db, user.id, for_update=False))
    if cart.restaurant is None:
        raise CommerceError(500, "Cart restaurant is missing")

    return OrderPreviewRead(
        restaurant_id=cart.restaurant_id,
        restaurant_name=cart.restaurant.name,
        delivery_address=_address_for(user, address),
        items=[
            OrderPreviewItem(
                dish_id=item.dish_id,
                name=item.dish.name,
                price=item.dish.price,
                quantity=item.quantity,
                subtotal=item.dish.price * item.quantity,
            )
            for item in sorted(cart.items, key=lambda item: item.dish_id)
        ],
        item_subtotal=item_subtotal,
        delivery_fee=0,
        final_total=item_subtotal,
    )


def place_order(
    db: Session,
    *,
    user: User,
    address: str | None,
) -> OrderRead:
    cart, item_subtotal = _validate_cart(
        _load_cart(db, user.id, for_update=True)
    )
    if cart.restaurant is None:
        raise CommerceError(500, "Cart restaurant is missing")

    db.scalars(
        select(CartItem)
        .where(CartItem.cart_id == cart.id)
        .with_for_update()
    ).all()

    order = Order(
        id=str(uuid4()),
        user_id=user.id,
        restaurant_id=cart.restaurant_id,
        status=OrderStatus.PLACED.value,
        item_subtotal=item_subtotal,
        delivery_fee=0,
        final_total=item_subtotal,
        delivery_address=_address_for(user, address),
    )
    db.add(order)
    db.flush()

    for item in cart.items:
        db.add(
            OrderItem(
                order_id=order.id,
                dish_id=item.dish_id,
                name=item.dish.name,
                price=item.dish.price,
                quantity=item.quantity,
                subtotal=item.dish.price * item.quantity,
            )
        )
        db.delete(item)
    cart.restaurant_id = None
    _commit(db)

    created = db.scalar(
        _order_query().where(
            Order.id == order.id,
            Order.user_id == user.id,
        )
    )
    if created is None:
        raise CommerceError(500, "Could not load placed order")
    return _order_to_schema(created)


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

    order.status = next_status.value
    _commit(db)
    refreshed = db.scalar(
        _order_query().where(
            Order.id == order.id,
            Order.user_id == order.user_id,
        )
    )
    if refreshed is None:
        raise CommerceError(500, "Could not load updated order")
    return _order_to_schema(refreshed)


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
