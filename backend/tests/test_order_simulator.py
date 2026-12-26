import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.database import (
    BACKEND_ROOT,
    Base,
    database_target_id,
    resolve_database_url,
)
from app.models.order import Order, OrderItem
from app.models.restaurant import Restaurant
from app.models.user import User
from app.schemas.commerce import OrderStatus
from app.services.order_service import cancel_order, get_order
from app.services.order_simulator import (
    poll_order_simulator_once,
)
import app.models  # noqa: F401 - register every model for the test database


@pytest.fixture
def simulator_store(tmp_path):
    database_path = tmp_path / "simulator.db"
    engine = create_engine(
        f"sqlite:///{database_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(
        bind=engine,
        autoflush=False,
        expire_on_commit=False,
    )
    placed_at = datetime(2026, 1, 2, 10, 0, tzinfo=UTC)

    with session_factory.begin() as db:
        db.add_all(
            [
                Restaurant(
                    id="R001",
                    name="Restaurant One",
                    city="Bengaluru",
                    cuisine="Indian",
                    description="First restaurant",
                    lat=12.9,
                    lng=77.6,
                    rating=4.5,
                    open_hours="09:00-22:00",
                    is_open=True,
                    price_band=2,
                ),
                Restaurant(
                    id="R002",
                    name="Restaurant Two",
                    city="Bengaluru",
                    cuisine="Indian",
                    description="Second restaurant",
                    lat=12.9,
                    lng=77.7,
                    rating=4.4,
                    open_hours="09:00-22:00",
                    is_open=True,
                    price_band=2,
                ),
            ]
        )
        db.add(
            User(
                id="user-1",
                name="Simulator Customer",
                email="simulator@example.com",
                password_hash="not-used",
                address="1 Test Road",
                city="Bengaluru",
                diet="veg",
                allergens=[],
                default_budget=500,
            )
        )
        db.add(
            Order(
                id="order-1",
                user_id="user-1",
                restaurant_id="R001",
                status=OrderStatus.PLACED.value,
                item_subtotal=200,
                delivery_fee=0,
                final_total=200,
                delivery_address="1 Test Road",
                created_at=placed_at,
                updated_at=placed_at,
                items=[
                    OrderItem(
                        restaurant_id="R001",
                        restaurant_name="Restaurant One",
                        name="Dish One",
                        price=100,
                        quantity=1,
                        subtotal=100,
                    ),
                    OrderItem(
                        restaurant_id="R002",
                        restaurant_name="Restaurant Two",
                        name="Dish Two",
                        price=100,
                        quantity=1,
                        subtotal=100,
                    ),
                ],
            )
        )

    yield database_path, engine, session_factory, placed_at
    engine.dispose()


def simulator_settings(**overrides) -> Settings:
    values = {
        "order_accept_delay_seconds": 15,
        "order_preparing_delay_seconds": 30,
        "order_dispatch_delay_seconds": 60,
        "order_delivery_delay_seconds": 90,
        **overrides,
    }
    return Settings(_env_file=None, **values)


def read_order(session_factory, *, user_id="user-1", order_id="order-1"):
    with session_factory() as db:
        return get_order(db, user_id=user_id, order_id=order_id)


def insert_placed_order(session_factory, order_id: str, created_at: datetime):
    with session_factory.begin() as db:
        db.add(
            Order(
                id=order_id,
                user_id="user-1",
                restaurant_id="R001",
                status=OrderStatus.PLACED.value,
                item_subtotal=100,
                delivery_fee=0,
                final_total=100,
                delivery_address="1 Test Road",
                created_at=created_at,
                updated_at=created_at,
                items=[
                    OrderItem(
                        restaurant_id="R001",
                        restaurant_name="Restaurant One",
                        name="Newly placed dish",
                        price=100,
                        quantity=1,
                        subtotal=100,
                    )
                ],
            )
        )


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def test_simulator_progresses_each_stage_only_after_its_delay(simulator_store):
    _, _, session_factory, placed_at = simulator_store
    settings = simulator_settings()

    initial = read_order(session_factory)
    assert initial.status == OrderStatus.PLACED
    assert [stage.status for stage in initial.lifecycle.stages] == [
        OrderStatus.PLACED,
        OrderStatus.ACCEPTED,
        OrderStatus.PREPARING,
        OrderStatus.OUT_FOR_DELIVERY,
        OrderStatus.DELIVERED,
    ]
    assert as_utc(initial.lifecycle.stages[0].occurred_at) == placed_at
    assert initial.lifecycle.next_expected_stage == OrderStatus.ACCEPTED
    initial_data = initial.model_dump(mode="json")
    assert initial_data["lifecycle"]["stages"][0]["occurred_at"].endswith("Z")

    assert poll_order_simulator_once(
        now=placed_at + timedelta(seconds=14),
        settings=settings,
        session_factory=session_factory,
    ) == 0
    assert read_order(session_factory).status == OrderStatus.PLACED
    assert poll_order_simulator_once(
        now=placed_at + timedelta(seconds=15),
        settings=settings,
        session_factory=session_factory,
    ) == 1
    accepted = read_order(session_factory)
    assert accepted.status == OrderStatus.ACCEPTED
    assert [
        stage.status for stage in accepted.lifecycle.completed_stages
    ] == [OrderStatus.PLACED]
    assert as_utc(accepted.lifecycle.stages[1].occurred_at) == (
        placed_at + timedelta(seconds=15)
    )
    assert accepted.lifecycle.next_expected_stage == OrderStatus.PREPARING
    assert poll_order_simulator_once(
        now=placed_at + timedelta(seconds=15),
        settings=settings,
        session_factory=session_factory,
    ) == 0

    transitions = (
        (45, OrderStatus.PREPARING, "preparing_at"),
        (105, OrderStatus.OUT_FOR_DELIVERY, "out_for_delivery_at"),
        (195, OrderStatus.DELIVERED, "delivered_at"),
    )
    for seconds, expected_status, timestamp_field in transitions:
        now = placed_at + timedelta(seconds=seconds)
        assert poll_order_simulator_once(
            now=now,
            settings=settings,
            session_factory=session_factory,
        ) == 1
        current = read_order(session_factory)
        assert current.status == expected_status
        with session_factory() as db:
            order = db.get(Order, "order-1")
            assert order is not None
            assert as_utc(getattr(order, timestamp_field)) == now

    assert current.lifecycle.is_delivered is True
    assert current.lifecycle.next_expected_stage is None
    with session_factory() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 1
        assert len(db.get(Order, "order-1").items) == 2


def test_simulator_waits_for_every_restaurant_in_a_combined_order(simulator_store):
    _, _, session_factory, placed_at = simulator_store
    with session_factory.begin() as db:
        second_restaurant = db.get(Restaurant, "R002")
        assert second_restaurant is not None
        second_restaurant.is_open = False

    assert poll_order_simulator_once(
        now=placed_at + timedelta(seconds=30),
        settings=simulator_settings(),
        session_factory=session_factory,
    ) == 0
    order = read_order(session_factory)
    assert order.status == OrderStatus.PLACED
    assert {group.restaurant_id for group in order.restaurant_groups} == {
        "R001",
        "R002",
    }
    assert len(order.items) == 2

    with session_factory.begin() as db:
        second_restaurant = db.get(Restaurant, "R002")
        assert second_restaurant is not None
        second_restaurant.is_open = True
    assert poll_order_simulator_once(
        now=placed_at + timedelta(seconds=30),
        settings=simulator_settings(),
        session_factory=session_factory,
    ) == 1
    assert read_order(session_factory).status == OrderStatus.ACCEPTED


def test_large_poll_delay_still_advances_only_one_stage_per_pass(simulator_store):
    _, _, session_factory, placed_at = simulator_store
    settings = simulator_settings()
    delayed_now = placed_at + timedelta(days=1)

    assert poll_order_simulator_once(
        now=delayed_now,
        settings=settings,
        session_factory=session_factory,
    ) == 1
    assert read_order(session_factory).status == OrderStatus.ACCEPTED
    assert poll_order_simulator_once(
        now=delayed_now,
        settings=settings,
        session_factory=session_factory,
    ) == 0
    assert read_order(session_factory).status != OrderStatus.DELIVERED
    assert poll_order_simulator_once(
        now=delayed_now + timedelta(seconds=30),
        settings=settings,
        session_factory=session_factory,
    ) == 1
    assert read_order(session_factory).status == OrderStatus.PREPARING


def test_cancelled_order_never_advances(simulator_store):
    _, _, session_factory, placed_at = simulator_store
    with session_factory() as db:
        cancel_order(db, user_id="user-1", order_id="order-1")

    assert poll_order_simulator_once(
        now=placed_at + timedelta(days=1),
        settings=simulator_settings(),
        session_factory=session_factory,
    ) == 0
    order = read_order(session_factory)
    assert order.status == OrderStatus.CANCELLED
    assert order.lifecycle.is_cancelled is True
    assert order.lifecycle.next_expected_stage is None


def test_two_workers_cannot_apply_the_same_transition(simulator_store):
    _, _, session_factory, placed_at = simulator_store
    now = placed_at + timedelta(seconds=15)
    settings = simulator_settings()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: poll_order_simulator_once(
                    now=now,
                    settings=settings,
                    session_factory=session_factory,
                ),
                range(2),
            )
        )

    assert sum(results) == 1
    order = read_order(session_factory)
    assert order.status == OrderStatus.ACCEPTED
    assert as_utc(order.lifecycle.stages[1].occurred_at) == now


def test_worker_restart_resumes_from_persisted_stage_timestamp(simulator_store):
    database_path, engine, _, placed_at = simulator_store
    settings = simulator_settings()
    assert poll_order_simulator_once(
        now=placed_at + timedelta(seconds=15),
        settings=settings,
        session_factory=sessionmaker(bind=engine, expire_on_commit=False),
    ) == 1
    engine.dispose()

    restarted_engine = create_engine(
        f"sqlite:///{database_path}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    restarted_factory = sessionmaker(
        bind=restarted_engine,
        autoflush=False,
        expire_on_commit=False,
    )
    assert poll_order_simulator_once(
        now=placed_at + timedelta(seconds=45),
        settings=settings,
        session_factory=restarted_factory,
    ) == 1
    order = read_order(restarted_factory)
    assert order.status == OrderStatus.PREPARING
    assert as_utc(order.lifecycle.stages[1].occurred_at) == (
        placed_at + timedelta(seconds=15)
    )
    assert as_utc(order.lifecycle.stages[2].occurred_at) == (
        placed_at + timedelta(seconds=45)
    )
    restarted_engine.dispose()


def test_poll_finds_orders_placed_after_the_worker_started(simulator_store, caplog):
    caplog.set_level(logging.INFO)
    _, _, session_factory, placed_at = simulator_store
    settings = simulator_settings()

    assert poll_order_simulator_once(
        now=placed_at + timedelta(seconds=14),
        settings=settings,
        session_factory=session_factory,
    ) == 0
    insert_placed_order(session_factory, "order-new", placed_at)

    assert poll_order_simulator_once(
        now=placed_at + timedelta(seconds=15),
        settings=settings,
        session_factory=session_factory,
    ) == 2
    assert read_order(session_factory, order_id="order-new").status == OrderStatus.ACCEPTED
    assert "Order simulator found 2 eligible order(s)" in caplog.text
    assert "order_id=order-new from=PLACED to=ACCEPTED" in caplog.text
    assert "Order simulator poll completed; committed_transitions=2" in caplog.text


def test_multiple_orders_advance_independently_from_their_placed_at(simulator_store):
    _, _, session_factory, placed_at = simulator_store
    insert_placed_order(
        session_factory,
        "order-later",
        placed_at + timedelta(seconds=10),
    )
    settings = simulator_settings()

    assert poll_order_simulator_once(
        now=placed_at + timedelta(seconds=15),
        settings=settings,
        session_factory=session_factory,
    ) == 1
    assert read_order(session_factory).status == OrderStatus.ACCEPTED
    assert read_order(
        session_factory,
        order_id="order-later",
    ).status == OrderStatus.PLACED

    assert poll_order_simulator_once(
        now=placed_at + timedelta(seconds=25),
        settings=settings,
        session_factory=session_factory,
    ) == 1
    assert read_order(
        session_factory,
        order_id="order-later",
    ).status == OrderStatus.ACCEPTED


def test_one_order_database_error_does_not_stop_other_orders(
    simulator_store,
    caplog,
):
    _, _, session_factory, placed_at = simulator_store
    insert_placed_order(session_factory, "order-next", placed_at)
    calls = 0

    def fail_one_transition():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OperationalError("update", {}, OSError("database unavailable"))
        return session_factory()

    advanced = poll_order_simulator_once(
        now=placed_at + timedelta(seconds=15),
        settings=simulator_settings(),
        session_factory=fail_one_transition,
    )

    assert advanced == 1
    assert read_order(session_factory).status == OrderStatus.PLACED
    assert read_order(
        session_factory,
        order_id="order-next",
    ).status == OrderStatus.ACCEPTED
    assert "continuing with other orders" in caplog.text


def test_relative_sqlite_url_is_shared_across_api_and_worker_working_directories():
    api_database = resolve_database_url("sqlite:///./twiggy.db")
    simulator_database = resolve_database_url("sqlite:///./twiggy.db")

    expected = str((BACKEND_ROOT / "twiggy.db").resolve())
    assert api_database == simulator_database
    assert api_database.database == expected
    assert database_target_id(api_database) == database_target_id(simulator_database)


def test_temporary_database_failure_is_retried_on_later_poll(
    simulator_store,
    caplog,
):
    _, _, session_factory, placed_at = simulator_store
    settings = simulator_settings()
    attempts = 0

    def fail_once():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OperationalError("connect", {}, OSError("database unavailable"))
        return session_factory()

    now = placed_at + timedelta(seconds=15)
    assert poll_order_simulator_once(
        now=now,
        settings=settings,
        session_factory=fail_once,
    ) == 0
    assert "retrying next poll" in caplog.text
    assert poll_order_simulator_once(
        now=now,
        settings=settings,
        session_factory=fail_once,
    ) == 1
    assert read_order(session_factory).status == OrderStatus.ACCEPTED


def test_historical_order_lifecycle_is_readable_without_invented_times(simulator_store):
    _, _, session_factory, placed_at = simulator_store
    historical_updated = placed_at + timedelta(days=1)
    with session_factory.begin() as db:
        order = db.get(Order, "order-1")
        assert order is not None
        order.status = OrderStatus.PREPARING.value
        order.updated_at = historical_updated

    history = read_order(session_factory)
    assert as_utc(history.created_at) == placed_at
    assert as_utc(history.lifecycle.stages[0].occurred_at) == placed_at
    assert history.lifecycle.stages[1].occurred_at is None
    assert as_utc(history.lifecycle.stages[2].occurred_at) == historical_updated
    with session_factory() as db:
        stored = db.get(Order, "order-1")
        assert stored is not None
        assert stored.accepted_at is None
        assert stored.preparing_at is None


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("order_accept_delay_seconds", -1),
        ("order_preparing_delay_seconds", "invalid"),
        ("order_dispatch_delay_seconds", -0.5),
        ("order_delivery_delay_seconds", "-10"),
        ("order_delivery_delay_seconds", "inf"),
        ("order_accept_delay_seconds", "nan"),
        ("order_simulator_poll_seconds", 0),
    ],
)
def test_simulator_timing_configuration_rejects_invalid_values(name, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{name: value})


def test_simulator_timing_defaults_and_environment_overrides(monkeypatch):
    defaults = Settings(_env_file=None)
    assert defaults.order_accept_delay_seconds == 15
    assert defaults.order_preparing_delay_seconds == 30
    assert defaults.order_dispatch_delay_seconds == 60
    assert defaults.order_delivery_delay_seconds == 90

    monkeypatch.setenv("ORDER_ACCEPT_DELAY_SECONDS", "3")
    monkeypatch.setenv("ORDER_DELIVERY_DELAY_SECONDS", "7")
    configured = Settings(_env_file=None)
    assert configured.order_accept_delay_seconds == 3
    assert configured.order_delivery_delay_seconds == 7
