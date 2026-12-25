from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.database import Base, ensure_sqlite_commerce_schema
import app.models  # noqa: F401
from app.models.dish import Dish
from app.models.restaurant import Restaurant
from app.models.user import User


def create_legacy_commerce_tables(engine) -> None:
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE carts (
                id VARCHAR(36) PRIMARY KEY,
                user_id VARCHAR(36) NOT NULL,
                restaurant_id VARCHAR(16),
                status VARCHAR(16) NOT NULL,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            )
            """
        )
        connection.exec_driver_sql(
            """
            CREATE TABLE cart_items (
                id VARCHAR(36) PRIMARY KEY,
                cart_id VARCHAR(36) NOT NULL,
                dish_id VARCHAR(16) NOT NULL,
                quantity INTEGER NOT NULL,
                unit_price INTEGER NOT NULL,
                subtotal INTEGER NOT NULL
            )
            """
        )
        connection.exec_driver_sql(
            """
            CREATE TABLE orders (
                id VARCHAR(36) PRIMARY KEY,
                user_id VARCHAR(36) NOT NULL,
                restaurant_id VARCHAR(16) NOT NULL,
                order_number VARCHAR(32) NOT NULL,
                status VARCHAR(32) NOT NULL,
                subtotal INTEGER NOT NULL,
                delivery_fee FLOAT NOT NULL,
                total_amount FLOAT NOT NULL,
                delivery_address VARCHAR(500) NOT NULL,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            )
            """
        )
        connection.exec_driver_sql(
            """
            CREATE TABLE order_items (
                id VARCHAR(36) PRIMARY KEY,
                order_id VARCHAR(36) NOT NULL,
                dish_id VARCHAR(16) NOT NULL,
                dish_name_snapshot VARCHAR(255) NOT NULL,
                quantity INTEGER NOT NULL,
                unit_price INTEGER NOT NULL,
                subtotal INTEGER NOT NULL
            )
            """
        )


def test_empty_legacy_commerce_schema_is_rebuilt(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'legacy.db'}",
        connect_args={"check_same_thread": False},
    )
    create_legacy_commerce_tables(engine)

    ensure_sqlite_commerce_schema(engine)
    Base.metadata.create_all(engine)

    with engine.connect() as connection:
        cart_columns = {
            row[1]: row[2]
            for row in connection.exec_driver_sql(
                "PRAGMA table_info(carts)"
            ).fetchall()
        }
        cart_item_columns = {
            row[1]: row[2]
            for row in connection.exec_driver_sql(
                "PRAGMA table_info(cart_items)"
            ).fetchall()
        }
        order_columns = {
            row[1]: row[2]
            for row in connection.exec_driver_sql(
                "PRAGMA table_info(orders)"
            ).fetchall()
        }
        order_item_columns = {
            row[1]: row[2]
            for row in connection.exec_driver_sql(
                "PRAGMA table_info(order_items)"
            ).fetchall()
        }

    assert cart_columns["id"] == "INTEGER"
    assert "status" not in cart_columns
    assert cart_item_columns["id"] == "INTEGER"
    assert "unit_price" not in cart_item_columns
    assert "item_subtotal" in order_columns
    assert "final_total" in order_columns
    assert "name" in order_item_columns
    assert "price" in order_item_columns


def test_fresh_database_initialization_works(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'fresh.db'}",
        connect_args={"check_same_thread": False},
    )

    ensure_sqlite_commerce_schema(engine)
    Base.metadata.create_all(engine)
    ensure_sqlite_commerce_schema(engine)
    Base.metadata.create_all(engine)

    with engine.connect() as connection:
        table_names = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }

    assert {
        "users",
        "restaurants",
        "dishes",
        "carts",
        "cart_items",
        "orders",
        "order_items",
        "checkout_confirmations",
    }.issubset(table_names)


def test_repeated_startup_is_idempotent(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'repeat.db'}",
        connect_args={"check_same_thread": False},
    )
    create_legacy_commerce_tables(engine)

    ensure_sqlite_commerce_schema(engine)
    Base.metadata.create_all(engine)
    ensure_sqlite_commerce_schema(engine)
    Base.metadata.create_all(engine)

    with engine.connect() as connection:
        cart_columns = {
            row[1]
            for row in connection.exec_driver_sql(
                "PRAGMA table_info(carts)"
            ).fetchall()
        }
        confirmation_columns = {
            row[1]
            for row in connection.exec_driver_sql(
                "PRAGMA table_info(checkout_confirmations)"
            ).fetchall()
        }

    assert "status" not in cart_columns
    assert "confirmation_hash" in confirmation_columns


def test_non_empty_legacy_commerce_schema_is_not_dropped(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'legacy-data.db'}",
        connect_args={"check_same_thread": False},
    )
    create_legacy_commerce_tables(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            INSERT INTO carts (
                id, user_id, restaurant_id, status, created_at, updated_at
            ) VALUES (
                'old-cart', 'old-user', 'R001', 'ACTIVE',
                CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            )
            """
        )
        connection.exec_driver_sql(
            """
            INSERT INTO orders (
                id, user_id, restaurant_id, order_number, status, subtotal,
                delivery_fee, total_amount, delivery_address, created_at, updated_at
            ) VALUES (
                'old-order', 'old-user', 'R001', 'OLD-1', 'PLACED', 100,
                0, 100, 'Old address', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            )
            """
        )

    try:
        ensure_sqlite_commerce_schema(engine)
    except RuntimeError as exc:
        assert "non-empty legacy commerce" in str(exc)
    else:
        raise AssertionError("Non-empty legacy schema should not be migrated")

    with engine.connect() as connection:
        assert connection.exec_driver_sql(
            "SELECT id FROM carts WHERE id='old-cart'"
        ).scalar_one() == "old-cart"
        assert connection.exec_driver_sql(
            "SELECT id FROM orders WHERE id='old-order'"
        ).scalar_one() == "old-order"


def test_migration_failure_rolls_back_midway(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'rollback.db'}",
        connect_args={"check_same_thread": False},
    )
    create_legacy_commerce_tables(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE checkout_confirmations (
                id INTEGER PRIMARY KEY,
                confirmation_hash VARCHAR(64) NOT NULL
            )
            """
        )
        connection.exec_driver_sql(
            """
            DROP TABLE order_items
            """
        )
        connection.exec_driver_sql(
            """
            CREATE VIEW order_items AS
            SELECT id, order_id, dish_id, dish_name_snapshot,
                   quantity, unit_price, subtotal
            FROM cart_items
            """
        )

    try:
        ensure_sqlite_commerce_schema(engine)
    except Exception:
        pass
    else:
        raise AssertionError("The migration should fail on a view named order_items")

    with engine.connect() as connection:
        table_names = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
        }
        assert "checkout_confirmations" in table_names
        assert "order_items" in table_names
        assert connection.exec_driver_sql(
            "SELECT COUNT(*) FROM checkout_confirmations"
        ).scalar_one() == 0


def test_existing_core_dataset_rows_survive_empty_migration(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'preserve.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(
        engine,
        tables=[
            User.__table__,
            Restaurant.__table__,
            Dish.__table__,
        ],
    )
    create_legacy_commerce_tables(engine)

    Session = sessionmaker(bind=engine)
    with Session.begin() as db:
        db.add(
            User(
                id="preserve-user",
                name="Preserve",
                email="preserve@example.com",
                password_hash="hash",
                address="Address",
                city="Bengaluru",
                diet="veg",
                allergens=[],
                default_budget=500,
            )
        )
        db.add(
            Restaurant(
                id="R999",
                name="Preserve Restaurant",
                city="Bengaluru",
                cuisine="South Indian",
                description="Preserved",
                lat=1,
                lng=1,
                rating=4,
                open_hours="10:00-23:00",
                is_open=True,
                price_band=1,
            )
        )
        db.flush()
        db.add(
            Dish(
                id="D9999",
                restaurant_id="R999",
                name="Preserved Dish",
                veg_type="veg",
                jain_friendly=True,
                spice_level=1,
                allergens=[],
                price=100,
                prep_minutes=10,
                rating=4,
            )
        )

    ensure_sqlite_commerce_schema(engine)
    Base.metadata.create_all(engine)

    with Session() as db:
        assert db.scalar(select(User).where(User.id == "preserve-user"))
        assert db.scalar(select(Restaurant).where(Restaurant.id == "R999"))
        assert db.scalar(select(Dish).where(Dish.id == "D9999"))
