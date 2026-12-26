import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, exists, func, or_, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import (
    SessionLocal,
    database_target_id,
    engine,
    initialize_database,
)
import app.models  # noqa: F401 - register every model before database initialization
from app.models.order import Order, OrderItem
from app.models.restaurant import Restaurant
from app.schemas.commerce import OrderStatus

logger = logging.getLogger(__name__)
MAX_ORDERS_PER_POLL = 100


def _transition_settings(settings: Settings):
    return {
        OrderStatus.PLACED: (
            OrderStatus.ACCEPTED,
            "accepted_at",
            Order.created_at,
            settings.order_accept_delay_seconds,
        ),
        OrderStatus.ACCEPTED: (
            OrderStatus.PREPARING,
            "preparing_at",
            Order.accepted_at,
            settings.order_preparing_delay_seconds,
        ),
        OrderStatus.PREPARING: (
            OrderStatus.OUT_FOR_DELIVERY,
            "out_for_delivery_at",
            Order.preparing_at,
            settings.order_dispatch_delay_seconds,
        ),
        OrderStatus.OUT_FOR_DELIVERY: (
            OrderStatus.DELIVERED,
            "delivered_at",
            Order.out_for_delivery_at,
            settings.order_delivery_delay_seconds,
        ),
    }


def _order_has_restaurant_items():
    return exists(
        select(1).where(OrderItem.order_id == Order.id)
    )


def _order_has_unavailable_restaurant():
    return exists(
        select(1)
        .select_from(OrderItem)
        .outerjoin(Restaurant, Restaurant.id == OrderItem.restaurant_id)
        .where(
            OrderItem.order_id == Order.id,
            or_(
                Restaurant.id.is_(None),
                Restaurant.is_open.is_(False),
            ),
        )
    )


def _transition_due_condition(status: OrderStatus, settings: Settings, now: datetime):
    _, timestamp_field, anchor_column, delay_seconds = _transition_settings(settings)[
        status
    ]
    timestamp_column = getattr(Order, timestamp_field)
    anchor = anchor_column
    if status != OrderStatus.PLACED:
        anchor = func.coalesce(anchor_column, Order.updated_at)
    cutoff = now - timedelta(seconds=delay_seconds)
    return and_(
        Order.status == status.value,
        timestamp_column.is_(None),
        anchor <= cutoff,
        _order_has_restaurant_items(),
        ~_order_has_unavailable_restaurant(),
    )


def advance_due_orders(
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
    session_factory: Callable[[], Session] = SessionLocal,
) -> int:
    """Persist at most one due lifecycle transition per order in this polling pass."""
    settings = settings or get_settings()
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("Simulator clock must return a timezone-aware timestamp")
    now = now.astimezone(UTC)

    transition_settings = _transition_settings(settings)
    due_by_status = {
        status: _transition_due_condition(status, settings, now)
        for status in transition_settings
    }
    with session_factory() as db:
        candidates = db.execute(
            select(Order.id, Order.status)
            .where(or_(*due_by_status.values()))
            .order_by(Order.created_at, Order.id)
            .limit(MAX_ORDERS_PER_POLL)
        ).all()

    logger.info("Order simulator found %d eligible order(s)", len(candidates))
    advanced = 0
    for order_id, raw_status in candidates:
        status = OrderStatus(raw_status)
        next_status, timestamp_field, _, _ = transition_settings[status]
        condition = due_by_status[status]
        try:
            with session_factory() as db:
                result = db.execute(
                    update(Order)
                    .where(
                        Order.id == order_id,
                        condition,
                    )
                    .values(
                        status=next_status.value,
                        **{
                            timestamp_field: now,
                            "updated_at": now,
                        },
                    )
                    .execution_options(synchronize_session=False)
                )
                if result.rowcount == 1:
                    db.commit()
                    advanced += 1
                    logger.info(
                        "Order transition committed; order_id=%s from=%s to=%s",
                        order_id,
                        status.value,
                        next_status.value,
                    )
                else:
                    db.rollback()
                    logger.info(
                        "Order transition skipped; order_id=%s "
                        "reason=state_changed_or_no_longer_eligible",
                        order_id,
                    )
        except SQLAlchemyError as exc:
            logger.error(
                "Order transition failed; order_id=%s error=%s; "
                "continuing with other orders",
                order_id,
                type(exc).__name__,
            )
    return advanced


def poll_order_simulator_once(
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
    session_factory: Callable[[], Session] = SessionLocal,
) -> int:
    settings = settings or get_settings()
    try:
        advanced = advance_due_orders(
            now=now,
            settings=settings,
            session_factory=session_factory,
        )
    except SQLAlchemyError as exc:
        logger.error(
            "Order simulator database operation failed (%s); retrying next poll",
            type(exc).__name__,
        )
        advanced = 0
    logger.info(
        "Order simulator poll completed; committed_transitions=%d",
        advanced,
    )
    return advanced


def run_order_simulator() -> None:
    settings = get_settings()
    while True:
        try:
            initialize_database()
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            break
        except SQLAlchemyError as exc:
            logger.error(
                "Order simulator database initialization failed (%s); retrying",
                type(exc).__name__,
            )
            time.sleep(settings.order_simulator_poll_seconds)
    logger.info(
        "Order simulator database connection established; target_id=%s",
        database_target_id(),
    )
    logger.info(
        "Order lifecycle simulator started; poll_interval_seconds=%s",
        settings.order_simulator_poll_seconds,
    )
    while True:
        advanced = poll_order_simulator_once(settings=settings)
        if advanced:
            logger.info("Advanced %d order lifecycle stage(s)", advanced)
        time.sleep(settings.order_simulator_poll_seconds)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_order_simulator()
