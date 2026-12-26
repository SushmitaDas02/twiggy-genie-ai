import json
import secrets
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.confirmation import CheckoutConfirmation
from app.models.order import Order
from app.models.user import User
from app.schemas.commerce import (
    ConfirmationPreviewRead,
    OrderPreviewRead,
    OrderRead,
)
from app.services.errors import CommerceError
from app.services.order_service import place_order as place_order_service
from app.services.order_service import get_order
from app.services.order_service import preview_order
from app.services.order_service import stamp_order_placement


def hash_confirmation_id(confirmation_id: str) -> str:
    return sha256(confirmation_id.encode("utf-8")).hexdigest()


def _snapshot_from_preview(preview: OrderPreviewRead) -> dict[str, object]:
    return {
        "restaurant_id": preview.restaurant_id,
        "restaurant_name": preview.restaurant_name,
        "delivery_address": preview.delivery_address,
        "items": [
            {
                "dish_id": item.dish_id,
                "restaurant_id": item.restaurant_id,
                "restaurant_name": item.restaurant_name,
                "name": item.name,
                "price": item.price,
                "quantity": item.quantity,
                "subtotal": item.subtotal,
            }
            for item in preview.items
        ],
        "restaurant_groups": [
            {
                "restaurant_id": group.restaurant_id,
                "restaurant_name": group.restaurant_name,
                "items": [
                    {
                        "dish_id": item.dish_id,
                        "restaurant_id": item.restaurant_id,
                        "restaurant_name": item.restaurant_name,
                        "name": item.name,
                        "price": item.price,
                        "quantity": item.quantity,
                        "subtotal": item.subtotal,
                    }
                    for item in group.items
                ],
                "subtotal": group.subtotal,
            }
            for group in preview.restaurant_groups
        ],
        "item_subtotal": preview.item_subtotal,
        "delivery_fee": preview.delivery_fee,
        "final_total": preview.final_total,
    }


def _normalize_checkout_snapshot(
    snapshot: dict[str, object],
) -> dict[str, object] | None:
    restaurant_id = snapshot.get("restaurant_id")
    restaurant_name = snapshot.get("restaurant_name")
    raw_items = snapshot.get("items")
    if (
        not isinstance(restaurant_id, str)
        or not isinstance(restaurant_name, str)
        or not isinstance(raw_items, list)
    ):
        return None

    grouped: dict[tuple[str, str], list[dict[str, object]]] = {}
    items: list[dict[str, object]] = []
    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            return None
        item_restaurant_id = raw_item.get("restaurant_id", restaurant_id)
        item_restaurant_name = raw_item.get("restaurant_name", restaurant_name)
        if not isinstance(item_restaurant_id, str) or not isinstance(
            item_restaurant_name, str
        ):
            return None
        item = {
            "dish_id": raw_item.get("dish_id"),
            "restaurant_id": item_restaurant_id,
            "restaurant_name": item_restaurant_name,
            "name": raw_item.get("name"),
            "price": raw_item.get("price"),
            "quantity": raw_item.get("quantity"),
            "subtotal": raw_item.get("subtotal"),
        }
        if (
            not isinstance(item["dish_id"], str)
            or not isinstance(item["name"], str)
            or not isinstance(item["price"], int)
            or not isinstance(item["quantity"], int)
            or not isinstance(item["subtotal"], int)
        ):
            return None
        items.append(item)
        grouped.setdefault(
            (item_restaurant_id, item_restaurant_name),
            [],
        ).append(item)

    items.sort(key=lambda item: (item["restaurant_id"], item["dish_id"]))
    restaurant_groups = [
        {
            "restaurant_id": group_id,
            "restaurant_name": group_name,
            "items": sorted(
                group_items,
                key=lambda item: item["dish_id"],
            ),
            "subtotal": sum(item["subtotal"] for item in group_items),
        }
        for (group_id, group_name), group_items in sorted(grouped.items())
    ]
    if "restaurant_groups" in snapshot:
        stored_groups = snapshot.get("restaurant_groups")
        if stored_groups != restaurant_groups:
            return None

    return {
        "restaurant_id": restaurant_id,
        "restaurant_name": restaurant_name,
        "delivery_address": snapshot.get("delivery_address"),
        "items": items,
        "restaurant_groups": restaurant_groups,
        "item_subtotal": snapshot.get("item_subtotal"),
        "delivery_fee": snapshot.get("delivery_fee"),
        "final_total": snapshot.get("final_total"),
    }


def _snapshot_hash(snapshot: dict[str, object]) -> str:
    canonical = json.dumps(
        snapshot,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return sha256(canonical.encode("utf-8")).hexdigest()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _load_user(db: Session, user_id: str) -> User:
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise CommerceError(401, "Authentication required")
    return user


def _existing_order_for_consumed_confirmation(
    db: Session,
    *,
    confirmation: CheckoutConfirmation,
    user_id: str,
) -> OrderRead:
    if confirmation.order_id is None:
        raise CommerceError(409, "Confirmation result is unavailable")
    return get_order(
        db,
        user_id=user_id,
        order_id=confirmation.order_id,
    )


def invalidate_user_confirmations(db: Session, user_id: str) -> None:
    now = datetime.now(UTC)
    db.execute(
        update(CheckoutConfirmation)
        .where(
            CheckoutConfirmation.user_id == user_id,
            CheckoutConfirmation.consumed_at.is_(None),
            CheckoutConfirmation.invalidated_at.is_(None),
        )
        .values(invalidated_at=now)
        .execution_options(synchronize_session=False)
    )


def create_checkout_preview(
    db: Session,
    *,
    user: User,
) -> ConfirmationPreviewRead:
    preview = preview_order(db, user=user, address=None)
    snapshot = _snapshot_from_preview(preview)
    confirmation_id = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    expires_at = now + timedelta(
        minutes=get_settings().confirmation_expiry_minutes
    )

    db.add(
        CheckoutConfirmation(
            confirmation_hash=hash_confirmation_id(confirmation_id),
            user_id=user.id,
            restaurant_id=preview.restaurant_id,
            cart_snapshot=snapshot,
            snapshot_hash=_snapshot_hash(snapshot),
            delivery_address=preview.delivery_address,
            item_subtotal=preview.item_subtotal,
            delivery_fee=preview.delivery_fee,
            final_total=preview.final_total,
            created_at=now,
            expires_at=expires_at,
        )
    )
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise CommerceError(500, "Could not create checkout preview") from exc

    return ConfirmationPreviewRead(
        **preview.model_dump(),
        confirmation_id=confirmation_id,
        expires_at=expires_at,
    )


def consume_checkout_confirmation(
    db: Session,
    *,
    user_id: str,
    confirmation_id: str,
    confirmed: bool,
) -> OrderRead:
    if confirmed is not True:
        raise CommerceError(400, "Explicit confirmation is required")

    now = datetime.now(UTC)
    confirmation_hash = hash_confirmation_id(confirmation_id)
    confirmation = db.scalar(
        select(CheckoutConfirmation).where(
            CheckoutConfirmation.confirmation_hash == confirmation_hash
        )
    )
    if confirmation is None or confirmation.user_id != user_id:
        raise CommerceError(404, "Confirmation not found")
    if confirmation.consumed_at is not None:
        return _existing_order_for_consumed_confirmation(
            db,
            confirmation=confirmation,
            user_id=user_id,
        )
    if confirmation.invalidated_at is not None:
        raise CommerceError(409, "Confirmation is no longer valid")
    if _as_utc(confirmation.expires_at) <= now:
        raise CommerceError(409, "Confirmation has expired")

    try:
        user = _load_user(db, user_id)
        current_preview = preview_order(
            db,
            user=user,
            address=None,
            for_update=True,
        )
        confirmation = db.scalar(
            select(CheckoutConfirmation)
            .where(CheckoutConfirmation.id == confirmation.id)
            .with_for_update()
        )
        if confirmation is None:
            raise CommerceError(404, "Confirmation not found")
        if confirmation.consumed_at is not None:
            db.rollback()
            return _existing_order_for_consumed_confirmation(
                db,
                confirmation=confirmation,
                user_id=user_id,
            )
        if confirmation.invalidated_at is not None:
            raise CommerceError(409, "Confirmation is no longer valid")
        if _as_utc(confirmation.expires_at) <= datetime.now(UTC):
            raise CommerceError(409, "Confirmation has expired")

        current_snapshot = _snapshot_from_preview(current_preview)
        stored_snapshot = confirmation.cart_snapshot
        if (
            not isinstance(stored_snapshot, dict)
            or confirmation.snapshot_hash != _snapshot_hash(stored_snapshot)
            or stored_snapshot.get("restaurant_id") != confirmation.restaurant_id
            or _normalize_checkout_snapshot(stored_snapshot) != current_snapshot
        ):
            raise CommerceError(
                409,
                "Confirmation no longer matches the current checkout",
            )

        order = place_order_service(
            db,
            user=user,
            address=None,
            commit=False,
        )
        consumed_at = datetime.now(UTC)
        result = db.execute(
            update(CheckoutConfirmation)
            .where(
                CheckoutConfirmation.id == confirmation.id,
                CheckoutConfirmation.consumed_at.is_(None),
                CheckoutConfirmation.invalidated_at.is_(None),
                CheckoutConfirmation.expires_at > consumed_at,
            )
            .values(
                consumed_at=consumed_at,
                order_id=order.id,
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            db.rollback()
            reconciled = db.scalar(
                select(CheckoutConfirmation).where(
                    CheckoutConfirmation.confirmation_hash
                    == confirmation_hash
                )
            )
            if (
                reconciled is not None
                and reconciled.user_id == user_id
                and reconciled.consumed_at is not None
            ):
                return _existing_order_for_consumed_confirmation(
                    db,
                    confirmation=reconciled,
                    user_id=user_id,
                )
            raise CommerceError(
                409,
                "Confirmation has already been consumed",
            )

        order_record = db.get(Order, order.id)
        if order_record is None:
            raise CommerceError(500, "Could not load placed order")
        stamp_order_placement(order_record)
        db.commit()
        return get_order(db, user_id=user_id, order_id=order.id)
    except CommerceError:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise CommerceError(500, "Could not place confirmed order") from exc
