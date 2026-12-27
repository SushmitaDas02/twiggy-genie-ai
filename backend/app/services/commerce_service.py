import hashlib
import json
import secrets
from collections import Counter
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.models.cart import Cart, CartItem
from app.models.dish import Dish
from app.models.order import Order, OrderItem
from app.models.order_status_history import OrderStatusHistory
from app.models.restaurant import Restaurant
from app.models.user import User
from app.config import get_settings
from app.models.confirmation import CheckoutConfirmation
from app.services.delivery_service import (
    dish_eta_minutes,
    require_restaurant_accepting_orders,
)
from app.services.profile_guardrails import dish_profile_conflicts
from app.schemas.commerce import (
    CartItemRead,
    CartRead,
    CheckoutLine,
    CheckoutPreview,
)


LIFECYCLE = {
    "PLACED": "ACCEPTED",
    "ACCEPTED": "PREPARING",
    "PREPARING": "OUT_FOR_DELIVERY",
    "OUT_FOR_DELIVERY": "DELIVERED",
}
CANCELLABLE = {"PLACED", "ACCEPTED", "PREPARING"}
HIGH_VALUE_THRESHOLD = 2000
ORDER_LIFECYCLE_SECONDS = 15
ORDER_LIFECYCLE_STAGES = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)


def conflict(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def filter_dishes_by_diet(query, classification: str, *, nonveg_all: bool = True):
    if classification == "jain":
        return query.where(Dish.jain_friendly.is_(True))
    if classification == "veg":
        return query.where(Dish.veg_type == "veg")
    if classification == "eggetarian":
        return query.where(Dish.veg_type.in_(["veg", "egg"]))
    if classification == "nonveg" and not nonveg_all:
        return query.where(Dish.veg_type == "nonveg")
    return query


def _requires_high_value_confirmation(user: User, total: int) -> bool:
    return total > HIGH_VALUE_THRESHOLD or (
        user.default_budget is not None and total > user.default_budget
    )


def _high_value_warning(user: User, total: int) -> str | None:
    if not _requires_high_value_confirmation(user, total):
        return None
    if total > HIGH_VALUE_THRESHOLD and total > user.default_budget:
        return (
            f"Order total ₹{total:,} exceeds the ₹{HIGH_VALUE_THRESHOLD:,} "
            f"high-value threshold and your saved budget of "
            f"₹{user.default_budget:,.0f}. "
            "A separate acknowledgment is required before order confirmation."
        )
    if total > HIGH_VALUE_THRESHOLD:
        return (
            f"Order total ₹{total:,} exceeds the ₹{HIGH_VALUE_THRESHOLD:,} high-value "
            "threshold. A separate acknowledgment is required before order confirmation."
        )
    return (
        f"Order total ₹{total:,} exceeds your saved budget of "
        f"₹{user.default_budget:,.0f}. A separate acknowledgment is required before "
        "order confirmation."
    )


def _lock_cart(db: Session, cart: Cart) -> None:
    dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
    if dialect == "sqlite":
        db.execute(
            update(Cart)
            .where(Cart.id == cart.id)
            .values(updated_at=datetime.now(UTC))
        )
    else:
        db.execute(
            select(Cart)
            .where(Cart.id == cart.id)
            .with_for_update()
        ).scalar_one_or_none()


def _invalidate_cart_confirmations(db: Session, cart: Cart) -> None:
    now = datetime.now(UTC)
    db.execute(
        update(CheckoutConfirmation)
        .where(
            CheckoutConfirmation.cart_id == cart.id,
            CheckoutConfirmation.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )


def _hash_confirmation_id(confirmation_id: str) -> str:
    return hashlib.sha256(confirmation_id.encode("utf-8")).hexdigest()


def _snapshot_hash(snapshot: dict) -> str:
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _checkout_snapshot(
    cart: Cart,
    preview: "CheckoutPreview",
) -> dict:
    return {
        "cart_id": cart.id,
        "cart_version": cart.version,
        "restaurant_id": preview.restaurant_id,
        "delivery_address": preview.delivery_address,
        "item_subtotal": preview.item_subtotal,
        "delivery_fee": preview.delivery_fee,
        "final_total": preview.final_total,
        "eta_minutes": preview.eta_minutes,
        "requires_high_value_confirmation": preview.requires_high_value_confirmation,
        "high_value_warning": preview.high_value_warning,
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
    }


def get_or_create_cart(db: Session, user: User) -> Cart:
    cart = db.scalar(select(Cart).where(Cart.user_id == user.id))
    if cart is None:
        cart = Cart(user_id=user.id)
        db.add(cart)
        db.flush()
    return cart


def cart_snapshot(db: Session, cart: Cart) -> tuple[str | None, list[tuple[CartItem, Dish]], int]:
    restaurant_id: str | None = None
    lines: list[tuple[CartItem, Dish]] = []
    subtotal = 0
    for item in list(cart.items):
        dish = db.get(Dish, item.dish_id)
        if dish is None:
            raise HTTPException(status_code=404, detail="Dish no longer exists")
        lines.append((item, dish))
        subtotal += dish.price * item.quantity
        if restaurant_id is None:
            restaurant_id = dish.restaurant_id
        elif restaurant_id != dish.restaurant_id:
            raise conflict("Cart contains dishes from multiple restaurants")
    return restaurant_id, lines, subtotal


def read_cart(db: Session, user: User) -> CartRead:
    cart = get_or_create_cart(db, user)
    restaurant_id, lines, subtotal = cart_snapshot(db, cart)
    items = [
        CartItemRead(
            id=item.id,
            dish_id=dish.id,
            dish_name=dish.name,
            restaurant_id=dish.restaurant_id,
            quantity=item.quantity,
            unit_price=dish.price,
            subtotal=dish.price * item.quantity,
        )
        for item, dish in lines
    ]
    return CartRead(id=cart.id, restaurant_id=restaurant_id, items=items, subtotal=subtotal)


def _validate_cart_profile(db: Session, user: User, cart: Cart) -> None:
    for item in cart.items:
        dish = db.get(Dish, item.dish_id)
        if dish is None or not dish.is_available:
            raise conflict("Dish is unavailable")
        conflicts = dish_profile_conflicts(dish, user)
        if conflicts:
            raise conflict(conflicts[0]["message"])


def _utc_datetime(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _record_initial_order_status(db: Session, order: Order) -> bool:
    if not order.status_history:
        db.add(
            OrderStatusHistory(
                order=order,
                status=order.status,
                changed_at=order.created_at,
            )
        )
        return True
    return False


def advance_order_lifecycle(
    db: Session,
    order: Order,
    now: datetime | None = None,
) -> list[str]:
    initial_status_recorded = _record_initial_order_status(db, order)
    if order.status in {"CANCELLED", "DELIVERED"}:
        return [order.status] if initial_status_recorded else []

    current_time = _utc_datetime(now or datetime.now(UTC))
    created_at = _utc_datetime(order.created_at)
    elapsed_seconds = max(0, (current_time - created_at).total_seconds())
    target_index = min(
        int(elapsed_seconds // ORDER_LIFECYCLE_SECONDS),
        len(ORDER_LIFECYCLE_STAGES) - 1,
    )
    try:
        current_index = ORDER_LIFECYCLE_STAGES.index(order.status)
    except ValueError:
        raise conflict(f"Unsupported order status {order.status}") from None

    changed_statuses = [order.status] if initial_status_recorded else []
    for stage_index in range(current_index + 1, target_index + 1):
        next_status = ORDER_LIFECYCLE_STAGES[stage_index]
        changed_at = created_at + timedelta(
            seconds=ORDER_LIFECYCLE_SECONDS * stage_index
        )
        order.status = next_status
        order.updated_at = changed_at
        db.add(
            OrderStatusHistory(
                order=order,
                status=next_status,
                changed_at=changed_at,
            )
        )
        changed_statuses.append(next_status)
    if changed_statuses:
        db.flush()
    return changed_statuses


def advance_orders_lifecycle(db: Session, orders: list[Order]) -> bool:
    changed = False
    for order in orders:
        if advance_order_lifecycle(db, order):
            changed = True
    if changed:
        db.commit()
    return changed


def order_eta_minutes(
    db: Session,
    user: User,
    restaurant_id: str,
    lines: list[CheckoutLine],
) -> int | None:
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        return None
    dish_ids = {line.dish_id for line in lines}
    dishes = list(db.scalars(select(Dish).where(Dish.id.in_(dish_ids))))
    estimates = [
        eta
        for dish in dishes
        if (eta := dish_eta_minutes(dish, restaurant, user)) is not None
    ]
    return max(estimates) if estimates else None


def _stage_eta_remaining_minutes(
    eta_minutes: int | None,
    status: str,
) -> int | None:
    if status in {"DELIVERED", "CANCELLED"}:
        return 0
    if eta_minutes is None:
        return None
    if status == "PLACED":
        return eta_minutes
    multipliers = {
        "ACCEPTED": 0.75,
        "PREPARING": 0.50,
        "OUT_FOR_DELIVERY": 0.20,
    }
    factor = multipliers.get(status, 1.0)
    return max(1, round(eta_minutes * factor))


def serialize_order(db: Session, order: Order) -> dict:
    advance_order_lifecycle(db, order)
    db.flush()
    eta_remaining = _stage_eta_remaining_minutes(order.eta_minutes, order.status)
    return {
        "id": order.id,
        "user_id": order.user_id,
        "restaurant_id": order.restaurant_id,
        "status": order.status,
        "item_subtotal": order.item_subtotal,
        "delivery_fee": order.delivery_fee,
        "final_total": order.final_total,
        "delivery_address": order.delivery_address,
        "created_at": _utc_datetime(order.created_at),
        "updated_at": _utc_datetime(order.updated_at),
        "eta_minutes": order.eta_minutes,
        "eta_remaining_minutes": eta_remaining,
        "items": [
            {
                "id": item.id,
                "dish_id": item.dish_id,
                "dish_name": item.dish_name,
                "unit_price": item.unit_price,
                "quantity": item.quantity,
                "subtotal": item.subtotal,
            }
            for item in order.items
        ],
        "status_history": [
            {
                "id": event.id,
                "status": event.status,
                "changed_at": _utc_datetime(event.changed_at),
            }
            for event in order.status_history
        ],
    }


def add_cart_item(db: Session, user: User, dish_id: str, quantity: int) -> CartRead:
    if quantity <= 0:
        raise HTTPException(status_code=422, detail="Quantity must be greater than zero")
    dish = db.get(Dish, dish_id)
    if dish is None:
        raise HTTPException(status_code=404, detail="Dish not found")
    if not dish.is_available:
        raise conflict("Dish is unavailable")
    restaurant = db.get(Restaurant, dish.restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    require_restaurant_accepting_orders(restaurant)
    profile = db.scalar(
        select(User)
        .where(User.id == user.id)
        .execution_options(populate_existing=True)
    )
    if profile is None or not profile.is_active:
        raise HTTPException(status_code=401, detail="Authenticated user profile not found")
    profile_conflicts = dish_profile_conflicts(dish, profile)
    if profile_conflicts:
        raise conflict(profile_conflicts[0]["message"])

    cart = get_or_create_cart(db, profile)
    _lock_cart(db, cart)
    _validate_cart_profile(db, profile, cart)
    current_restaurant, _, _ = cart_snapshot(db, cart)
    if current_restaurant is not None and current_restaurant != dish.restaurant_id:
        raise conflict("Cart already contains dishes from another restaurant")

    existing = db.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id)
    )
    if existing:
        existing.quantity += quantity
    else:
        db.add(CartItem(cart_id=cart.id, dish_id=dish_id, quantity=quantity))
    cart.version += 1
    _invalidate_cart_confirmations(db, cart)
    db.commit()
    db.refresh(cart)
    return read_cart(db, profile)


def update_cart_item(db: Session, user: User, item_id: str, quantity: int) -> CartRead:
    if quantity <= 0:
        raise HTTPException(status_code=422, detail="Quantity must be greater than zero")
    profile = db.scalar(
        select(User)
        .where(User.id == user.id)
        .execution_options(populate_existing=True)
    )
    if profile is None or not profile.is_active:
        raise HTTPException(status_code=401, detail="Authenticated user profile not found")
    cart = get_or_create_cart(db, profile)
    _lock_cart(db, cart)
    _validate_cart_profile(db, profile, cart)
    item = db.scalar(
        select(CartItem).where(
            CartItem.cart_id == cart.id,
            (CartItem.id == item_id) | (CartItem.dish_id == item_id),
        )
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Cart item not found")
    dish = db.get(Dish, item.dish_id)
    if dish is None or not dish.is_available:
        raise conflict("Dish is unavailable")
    restaurant = db.get(Restaurant, dish.restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    require_restaurant_accepting_orders(restaurant)
    item.quantity = quantity
    cart.version += 1
    _invalidate_cart_confirmations(db, cart)
    db.commit()
    db.refresh(cart)
    return read_cart(db, profile)


def remove_cart_item(db: Session, user: User, item_id: str) -> CartRead:
    cart = get_or_create_cart(db, user)
    _lock_cart(db, cart)
    item = db.scalar(
        select(CartItem).where(
            CartItem.cart_id == cart.id,
            (CartItem.id == item_id) | (CartItem.dish_id == item_id),
        )
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Cart item not found")
    db.delete(item)
    cart.version += 1
    _invalidate_cart_confirmations(db, cart)
    db.commit()
    db.refresh(cart)
    return read_cart(db, user)


def clear_cart(db: Session, user: User) -> CartRead:
    cart = get_or_create_cart(db, user)
    _lock_cart(db, cart)
    db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    cart.version += 1
    _invalidate_cart_confirmations(db, cart)
    db.commit()
    db.refresh(cart)
    return read_cart(db, user)


def build_checkout(db: Session, user: User, delivery_address: str | None = None) -> CheckoutPreview:
    cart = get_or_create_cart(db, user)
    restaurant_id, lines, subtotal = cart_snapshot(db, cart)
    if not lines:
        raise HTTPException(status_code=400, detail="Cart is empty")
    if restaurant_id is None:
        raise HTTPException(status_code=400, detail="Cart is empty")

    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    require_restaurant_accepting_orders(restaurant)

    checkout_lines = []
    for item, dish in lines:
        if not dish.is_available:
            raise conflict(f"Dish '{dish.name}' is unavailable")
        profile_conflicts = dish_profile_conflicts(dish, user)
        if profile_conflicts:
            raise conflict(profile_conflicts[0]["message"])
        checkout_lines.append(
            CheckoutLine(
                dish_id=dish.id,
                dish_name=dish.name,
                quantity=item.quantity,
                unit_price=dish.price,
                subtotal=dish.price * item.quantity,
            )
        )
    address = (delivery_address or user.address).strip()
    if not address:
        raise HTTPException(status_code=422, detail="A delivery address is required")

    return CheckoutPreview(
        restaurant_id=restaurant.id,
        restaurant_name=restaurant.name,
        delivery_address=address,
        items=checkout_lines,
        item_subtotal=subtotal,
        delivery_fee=0,
        final_total=subtotal,
        eta_minutes=order_eta_minutes(db, user, restaurant.id, checkout_lines),
        requires_high_value_confirmation=_requires_high_value_confirmation(
            user, subtotal
        ),
        high_value_warning=_high_value_warning(user, subtotal),
    )


def preview_confirmed_order(db: Session, user: User, delivery_address: str | None = None) -> tuple[CheckoutPreview, str]:
    cart = get_or_create_cart(db, user)
    _lock_cart(db, cart)
    preview = build_checkout(db, user, delivery_address)
    snapshot = _checkout_snapshot(cart, preview)
    snapshot_hash = _snapshot_hash(snapshot)
    confirmation_id = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    expiry = now + timedelta(seconds=get_settings().confirmation_expiry_seconds)
    db.add(
        CheckoutConfirmation(
            confirmation_hash=_hash_confirmation_id(confirmation_id),
            user_id=user.id,
            cart_id=cart.id,
            cart_version=cart.version,
            restaurant_id=preview.restaurant_id,
            snapshot=snapshot,
            snapshot_hash=snapshot_hash,
            item_subtotal=preview.item_subtotal,
            delivery_fee=preview.delivery_fee,
            final_total=preview.final_total,
            delivery_address=preview.delivery_address,
            created_at=now,
            expires_at=expiry,
        )
    )
    db.commit()
    return preview, confirmation_id


def _validated_confirmation(
    db: Session,
    user: User,
    confirmation_id: str,
    now: datetime,
) -> tuple[Cart, CheckoutConfirmation, CheckoutPreview]:
    cart = db.scalar(select(Cart).where(Cart.user_id == user.id))
    if cart is None:
        raise HTTPException(status_code=400, detail="Cart is empty")
    _lock_cart(db, cart)

    confirmation = db.scalar(
        select(CheckoutConfirmation)
        .where(
            CheckoutConfirmation.confirmation_hash
            == _hash_confirmation_id(confirmation_id.strip())
        )
        .with_for_update()
    )
    if confirmation is None:
        raise HTTPException(status_code=404, detail="Confirmation is invalid")
    if confirmation.user_id != user.id:
        raise HTTPException(status_code=403, detail="Confirmation does not belong to this user")
    if confirmation.consumed_at is not None:
        raise HTTPException(status_code=409, detail="Confirmation has already been used")
    expires_at = confirmation.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if expires_at <= now:
        raise HTTPException(status_code=410, detail="Confirmation has expired")
    if cart.version != confirmation.cart_version:
        raise HTTPException(status_code=409, detail="Cart has changed since checkout preview")

    preview = build_checkout(db, user)
    current_hash = _snapshot_hash(_checkout_snapshot(cart, preview))
    if (
        current_hash != confirmation.snapshot_hash
        or preview.restaurant_id != confirmation.restaurant_id
        or preview.delivery_address != confirmation.delivery_address
        or preview.item_subtotal != confirmation.item_subtotal
        or preview.delivery_fee != confirmation.delivery_fee
        or preview.final_total != confirmation.final_total
    ):
        raise HTTPException(
            status_code=409,
            detail="Checkout preview is stale; generate a new preview",
        )
    return cart, confirmation, preview


def acknowledge_high_value_confirmation(
    db: Session,
    user: User,
    confirmation_id: str,
    acknowledged: bool,
) -> CheckoutConfirmation:
    if not acknowledged:
        raise HTTPException(
            status_code=422,
            detail="Explicit high-value acknowledgment is required",
        )
    if not confirmation_id or not confirmation_id.strip():
        raise HTTPException(status_code=422, detail="A valid confirmation ID is required")

    now = datetime.now(UTC)
    transaction = db.begin() if not db.in_transaction() else db.begin_nested()
    try:
        with transaction:
            _, confirmation, preview = _validated_confirmation(
                db, user, confirmation_id, now
            )
            if not preview.requires_high_value_confirmation:
                raise HTTPException(
                    status_code=409,
                    detail="This checkout does not require high-value acknowledgment",
                )
            if confirmation.high_value_acknowledged_at is None:
                confirmation.high_value_acknowledged_at = now
                db.flush()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    if db.in_transaction():
        db.commit()
    db.refresh(confirmation)
    return confirmation


def place_confirmed_order(
    db: Session,
    user: User,
    confirmation_id: str,
    confirmed: bool,
) -> Order:
    if not confirmed:
        raise HTTPException(
            status_code=422,
            detail="Explicit confirmation is required to place the order",
        )
    if not confirmation_id or not confirmation_id.strip():
        raise HTTPException(status_code=422, detail="A valid confirmation ID is required")

    now = datetime.now(UTC)

    transaction = db.begin() if not db.in_transaction() else db.begin_nested()
    try:
        with transaction:
            cart, confirmation, preview = _validated_confirmation(
                db, user, confirmation_id, now
            )
            if (
                preview.requires_high_value_confirmation
                and confirmation.high_value_acknowledged_at is None
            ):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "HIGH_VALUE_CONFIRMATION_REQUIRED: acknowledge the high-value "
                        "warning separately before placing this order"
                    ),
                )

            order = Order(
                user_id=user.id,
                restaurant_id=preview.restaurant_id,
                status="PLACED",
                item_subtotal=preview.item_subtotal,
                delivery_fee=preview.delivery_fee,
                final_total=preview.final_total,
                delivery_address=preview.delivery_address,
                eta_minutes=order_eta_minutes(
                    db, user, preview.restaurant_id, preview.items
                ),
            )
            db.add(order)
            db.flush()
            _record_initial_order_status(db, order)

            for line in preview.items:
                db.add(
                    OrderItem(
                        order_id=order.id,
                        dish_id=line.dish_id,
                        dish_name=line.dish_name,
                        unit_price=line.unit_price,
                        quantity=line.quantity,
                        subtotal=line.subtotal,
                    )
                )

            dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
            expiry_query_now = (
                now.replace(tzinfo=None) if dialect == "sqlite" else now
            )
            consumed = db.execute(
                update(CheckoutConfirmation)
                .where(
                    CheckoutConfirmation.id == confirmation.id,
                    CheckoutConfirmation.consumed_at.is_(None),
                    CheckoutConfirmation.expires_at > expiry_query_now,
                )
                .values(consumed_at=now, order_id=order.id)
            )
            if consumed.rowcount != 1:
                raise HTTPException(status_code=409, detail="Confirmation has already been used")

            db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
            cart.version += 1
            db.flush()
            db.refresh(order)
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise
    if db.in_transaction():
        db.commit()
    db.refresh(order)
    return order


def place_order(db: Session, user: User, delivery_address: str | None = None) -> Order:
    preview = build_checkout(db, user, delivery_address)
    cart = get_or_create_cart(db, user)

    order = Order(
        user_id=user.id,
        restaurant_id=preview.restaurant_id,
        status="PLACED",
        item_subtotal=preview.item_subtotal,
        delivery_fee=preview.delivery_fee,
        final_total=preview.final_total,
        delivery_address=preview.delivery_address,
        eta_minutes=order_eta_minutes(db, user, preview.restaurant_id, preview.items),
    )
    db.add(order)
    db.flush()
    _record_initial_order_status(db, order)
    for line in preview.items:
        db.add(
            OrderItem(
                order_id=order.id,
                dish_id=line.dish_id,
                dish_name=line.dish_name,
                unit_price=line.unit_price,
                quantity=line.quantity,
                subtotal=line.subtotal,
            )
        )
    db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(order)
    return order


def transition_order_status(db: Session, order: Order, new_status: str) -> Order:
    if order.status == "DELIVERED":
        raise conflict("Delivered orders cannot change status")
    if order.status == "CANCELLED":
        raise conflict("Cancelled orders cannot change status")
    if new_status not in {"ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"}:
        raise HTTPException(status_code=422, detail="Invalid order status transition")
    if LIFECYCLE.get(order.status) != new_status:
        raise conflict(
            f"Invalid transition from {order.status} to {new_status}; lifecycle stages cannot be skipped"
        )
    _record_initial_order_status(db, order)
    changed_at = datetime.now(UTC)
    order.status = new_status
    order.updated_at = changed_at
    db.add(
        OrderStatusHistory(
            order=order,
            status=new_status,
            changed_at=changed_at,
        )
    )
    db.commit()
    db.refresh(order)
    return order


def cancel_order(db: Session, order: Order) -> Order:
    if order.status == "DELIVERED":
        raise conflict("Delivered orders cannot be cancelled")
    if order.status == "CANCELLED":
        raise conflict("Order is already cancelled")
    if order.status not in CANCELLABLE:
        raise conflict(f"Order in status {order.status} cannot be cancelled")
    _record_initial_order_status(db, order)
    changed_at = datetime.now(UTC)
    order.status = "CANCELLED"
    order.updated_at = changed_at
    db.add(
        OrderStatusHistory(
            order=order,
            status="CANCELLED",
            changed_at=changed_at,
        )
    )
    db.commit()
    db.refresh(order)
    return order


def get_usual_orders(db: Session, user: User) -> dict:
    orders = list(
        db.scalars(
            select(Order)
            .where(Order.user_id == user.id)
            .order_by(Order.created_at.desc())
        )
    )
    if advance_orders_lifecycle(db, orders):
        db.flush()
    eligible = [
        order for order in orders if order.status in {"PLACED", "DELIVERED"}
    ]
    if not eligible:
        return {
            "has_history": False,
            "restaurant_id": None,
            "restaurant_name": None,
            "dish_id": None,
            "dish_name": None,
            "order_count": 0,
            "message": "No placed or delivered orders are available for a usual yet.",
        }

    restaurant_counts = Counter(order.restaurant_id for order in eligible)
    usual_restaurant_id = None
    order_count = 0
    usual_dish_id = None
    usual_dish_name = None
    for restaurant_id, count in restaurant_counts.most_common():
        matching_orders = [
            order for order in eligible if order.restaurant_id == restaurant_id
        ]
        dish_counts = Counter(
            (item.dish_id, item.dish_name)
            for order in matching_orders
            for item in order.items
        )
        safe_dishes = [
            (dish_id, dish_name, count)
            for (dish_id, dish_name), count in dish_counts.most_common()
            if (dish := db.get(Dish, dish_id)) is not None
            and dish.is_available
            and not dish_profile_conflicts(dish, user)
        ]
        if safe_dishes:
            usual_restaurant_id = restaurant_id
            order_count = count
            usual_dish_id, usual_dish_name, _ = safe_dishes[0]
            break
    if usual_restaurant_id is None or usual_dish_id is None or usual_dish_name is None:
        return {
            "has_history": False,
            "restaurant_id": None,
            "restaurant_name": None,
            "dish_id": None,
            "dish_name": None,
            "order_count": 0,
            "message": (
                "No current menu dish from the order history is compatible with "
                "the saved diet and allergen profile."
            ),
        }
    restaurant = db.get(Restaurant, usual_restaurant_id)
    restaurant_name = restaurant.name if restaurant is not None else "your restaurant"
    return {
        "has_history": True,
        "restaurant_id": usual_restaurant_id,
        "restaurant_name": restaurant_name,
        "dish_id": usual_dish_id,
        "dish_name": usual_dish_name,
        "order_count": order_count,
        "message": (
            f"Your usual is {usual_dish_name} from {restaurant_name}, "
            f"based on {order_count} placed or delivered order(s)."
        ),
    }
