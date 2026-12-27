from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path

from sqlalchemy import create_engine, inspect
from sqlalchemy.schema import CreateTable
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


settings = get_settings()
BACKEND_ROOT = Path(__file__).resolve().parents[1]


def resolve_database_url(database_url: str | URL) -> URL:
    url = make_url(database_url) if isinstance(database_url, str) else database_url
    if url.get_backend_name() != "sqlite" or not url.database:
        return url
    database_path = Path(url.database)
    if url.database == ":memory:" or database_path.is_absolute():
        return url
    return url.set(database=str((BACKEND_ROOT / database_path).resolve()))


database_url = resolve_database_url(settings.database_url)
connect_args = (
    {"check_same_thread": False, "timeout": 30}
    if database_url.get_backend_name() == "sqlite"
    else {}
)
engine = create_engine(database_url, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def database_target_id(url: URL = database_url) -> str:
    if url.get_backend_name() == "sqlite":
        target = url.database or ":memory:"
    else:
        target = "|".join(
            (
                url.drivername,
                url.host or "",
                str(url.port or ""),
                url.database or "",
            )
        )
    return sha256(target.encode("utf-8")).hexdigest()[:12]


def _table_columns(connection, table_name: str) -> set[str]:
    rows = connection.exec_driver_sql(
        f'PRAGMA table_info("{table_name}")'
    ).fetchall()
    return {row[1] for row in rows}


def _table_is_legacy(connection, table_name: str) -> bool:
    rows = connection.exec_driver_sql(
        f'PRAGMA table_info("{table_name}")'
    ).fetchall()
    if not rows:
        return False
    columns = {row[1]: row for row in rows}
    if table_name == "carts":
        return (
            str(columns["id"][2]).upper() != "INTEGER"
            or "status" in columns
        )
    if table_name == "cart_items":
        return (
            str(columns["id"][2]).upper() != "INTEGER"
            or "unit_price" in columns
        )
    if table_name == "orders":
        return (
            "item_subtotal" not in columns
            or "final_total" not in columns
        )
    if table_name == "order_items":
        return "name" not in columns or "price" not in columns
    return False


def ensure_sqlite_commerce_schema(target_engine=engine) -> None:
    if not str(target_engine.url).startswith("sqlite"):
        return

    with target_engine.connect() as connection:
        legacy_tables = [
            table_name
            for table_name in ("carts", "cart_items", "orders", "order_items")
            if _table_is_legacy(connection, table_name)
        ]
        if not legacy_tables:
            return

        affected_tables = [
            "checkout_confirmations",
            "order_items",
            "orders",
            "cart_items",
            "carts",
        ]
        for table_name in affected_tables:
            if _table_columns(connection, table_name):
                row_count = connection.exec_driver_sql(
                    f'SELECT COUNT(*) FROM "{table_name}"'
                ).scalar_one()
                if row_count:
                    raise RuntimeError(
                        "Cannot automatically migrate non-empty legacy commerce "
                        f"table '{table_name}'. Back up and migrate it manually."
                    )

        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
        try:
            with connection.begin():
                for table_name in affected_tables:
                    connection.exec_driver_sql(
                        f'DROP TABLE IF EXISTS "{table_name}"'
                    )
                Base.metadata.create_all(bind=connection)
        finally:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()


def ensure_agent_schema(target_engine=engine) -> None:
    if not str(target_engine.url).startswith("sqlite"):
        return

    with target_engine.connect() as connection:
        rows = connection.exec_driver_sql(
            'PRAGMA table_info("pending_checkouts")'
        ).fetchall()
        if not rows:
            return
        columns = {row[1] for row in rows}
        is_legacy = (
            "confirmation_id" in columns
            or "encrypted_confirmation_id" not in columns
            or "confirmation_hash" not in columns
        )
        if not is_legacy:
            return

        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
        try:
            with connection.begin():
                connection.exec_driver_sql(
                    'DROP TABLE IF EXISTS "pending_checkouts"'
                )
                Base.metadata.create_all(bind=connection)
        finally:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()


def ensure_pending_claim_schema(target_engine=engine) -> None:
    """Add durable agent-claim fields without recreating pending-checkout rows."""
    with target_engine.begin() as connection:
        if connection.dialect.name == "sqlite":
            rows = connection.exec_driver_sql(
                'PRAGMA table_info("pending_checkouts")'
            ).fetchall()
            if not rows:
                return
            columns = {row[1] for row in rows}
            additions = {
                "claim_state": (
                    "VARCHAR(16) NOT NULL DEFAULT 'ACTIVE'"
                ),
                "claim_id": "VARCHAR(36)",
                "claimed_at": "DATETIME",
                "claim_lease_expires_at": "DATETIME",
                "completed_at": "DATETIME",
                "order_id": "VARCHAR(36)",
            }
            for name, definition in additions.items():
                if name not in columns:
                    connection.exec_driver_sql(
                        f'ALTER TABLE "pending_checkouts" '
                        f'ADD COLUMN "{name}" {definition}'
                    )
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "ix_pending_checkouts_claim_id "
                'ON "pending_checkouts" (claim_id)'
            )
        elif connection.dialect.name == "postgresql":
            additions = {
                "claim_state": "VARCHAR(16) NOT NULL DEFAULT 'ACTIVE'",
                "claim_id": "VARCHAR(36)",
                "claimed_at": "TIMESTAMP WITH TIME ZONE",
                "claim_lease_expires_at": "TIMESTAMP WITH TIME ZONE",
                "completed_at": "TIMESTAMP WITH TIME ZONE",
                "order_id": "VARCHAR(36)",
            }
            for name, definition in additions.items():
                connection.exec_driver_sql(
                    "ALTER TABLE pending_checkouts "
                    f"ADD COLUMN IF NOT EXISTS {name} {definition}"
                )
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "ix_pending_checkouts_claim_id "
                "ON pending_checkouts (claim_id)"
            )
        else:
            return

        connection.exec_driver_sql(
            """
            UPDATE pending_checkouts
            SET claim_state = 'CLAIMED',
                claim_id = 'legacy-claim-' || CAST(id AS VARCHAR),
                claimed_at = consumed_at,
                claim_lease_expires_at = consumed_at,
                consumed_at = NULL
            WHERE claim_id IS NULL
              AND consumed_at IS NOT NULL
              AND order_id IS NULL
            """
        )
        connection.exec_driver_sql(
            """
            UPDATE pending_checkouts
            SET claim_state = CASE
                WHEN consumed_at IS NOT NULL AND order_id IS NOT NULL
                    THEN 'COMPLETED'
                WHEN invalidated_at IS NOT NULL THEN 'INVALIDATED'
                ELSE 'ACTIVE'
            END
            WHERE claim_id IS NULL
            """
        )


def _sqlite_has_redundant_cart_unique_index(connection) -> bool:
    for row in connection.exec_driver_sql(
        'PRAGMA index_list("carts")'
    ).fetchall():
        if not row[2]:
            continue
        columns = tuple(
            item[2]
            for item in connection.exec_driver_sql(
                f'PRAGMA index_info("{row[1]}")'
            ).fetchall()
        )
        if columns == ("user_id", "restaurant_id"):
            return True
    return False


def _remove_sqlite_cart_restaurant_constraint(target_engine) -> None:
    with target_engine.connect() as connection:
        columns = _table_columns(connection, "carts")
        if not columns:
            return
        if not _sqlite_has_redundant_cart_unique_index(connection):
            return
        if columns != {"id", "user_id", "restaurant_id"}:
            raise RuntimeError(
                "Cannot safely remove the legacy cart constraint from a carts "
                "table with an unexpected schema"
            )
        if _table_columns(connection, "carts_multi_restaurant"):
            raise RuntimeError(
                "Unexpected carts_multi_restaurant table blocks the cart migration"
            )

        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
        try:
            with connection.begin():
                connection.exec_driver_sql(
                    """
                    CREATE TABLE carts_multi_restaurant (
                        id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                        user_id VARCHAR(36) NOT NULL,
                        restaurant_id VARCHAR(16),
                        CONSTRAINT uq_carts_user_id UNIQUE (user_id),
                        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
                        FOREIGN KEY(restaurant_id)
                            REFERENCES restaurants(id) ON DELETE RESTRICT
                    )
                    """
                )
                connection.exec_driver_sql(
                    """
                    INSERT INTO carts_multi_restaurant (id, user_id, restaurant_id)
                    SELECT id, user_id, restaurant_id FROM carts
                    """
                )
                connection.exec_driver_sql("DROP TABLE carts")
                connection.exec_driver_sql(
                    "ALTER TABLE carts_multi_restaurant RENAME TO carts"
                )
                connection.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS ix_carts_user_id ON carts (user_id)"
                )
                connection.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS ix_carts_restaurant_id "
                    "ON carts (restaurant_id)"
                )
        finally:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()


def ensure_multi_restaurant_schema(target_engine=engine) -> None:
    """Add restaurant snapshots to order items and remove the obsolete cart constraint."""
    dialect = target_engine.dialect.name
    if dialect == "sqlite":
        with target_engine.begin() as connection:
            columns = _table_columns(connection, "order_items")
            if columns:
                if "restaurant_id" not in columns:
                    connection.exec_driver_sql(
                        "ALTER TABLE order_items ADD COLUMN "
                        "restaurant_id VARCHAR(16) "
                        "REFERENCES restaurants(id) ON DELETE RESTRICT"
                    )
                if "restaurant_name" not in columns:
                    connection.exec_driver_sql(
                        "ALTER TABLE order_items ADD COLUMN "
                        "restaurant_name VARCHAR(255) NOT NULL DEFAULT ''"
                    )
                connection.exec_driver_sql(
                    """
                    UPDATE order_items
                    SET restaurant_id = (
                        SELECT orders.restaurant_id
                        FROM orders
                        WHERE orders.id = order_items.order_id
                    )
                    WHERE restaurant_id IS NULL
                    """
                )
                connection.exec_driver_sql(
                    """
                    UPDATE order_items
                    SET restaurant_name = (
                        SELECT restaurants.name
                        FROM orders
                        JOIN restaurants ON restaurants.id = orders.restaurant_id
                        WHERE orders.id = order_items.order_id
                    )
                    WHERE restaurant_name IS NULL OR restaurant_name = ''
                    """
                )
                missing = connection.exec_driver_sql(
                    """
                    SELECT COUNT(*) FROM order_items
                    WHERE restaurant_id IS NULL
                       OR restaurant_name IS NULL
                       OR restaurant_name = ''
                    """
                ).scalar_one()
                if missing:
                    raise RuntimeError(
                        "Could not backfill restaurant snapshots for "
                        f"{missing} order item(s)"
                    )
        _remove_sqlite_cart_restaurant_constraint(target_engine)
        return

    if dialect == "postgresql":
        with target_engine.begin() as connection:
            columns = {
                column["name"]
                for column in inspect(connection).get_columns("order_items")
            }
            if not columns:
                return
            connection.exec_driver_sql(
                "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS "
                "restaurant_id VARCHAR(16)"
            )
            connection.exec_driver_sql(
                "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS "
                "restaurant_name VARCHAR(255)"
            )
            connection.exec_driver_sql(
                """
                UPDATE order_items AS order_item
                SET restaurant_id = orders.restaurant_id
                FROM orders
                WHERE order_item.order_id = orders.id
                  AND order_item.restaurant_id IS NULL
                """
            )
            connection.exec_driver_sql(
                """
                UPDATE order_items AS order_item
                SET restaurant_name = restaurants.name
                FROM orders
                JOIN restaurants ON restaurants.id = orders.restaurant_id
                WHERE order_item.order_id = orders.id
                  AND (
                    order_item.restaurant_name IS NULL
                    OR order_item.restaurant_name = ''
                  )
                """
            )
            missing = connection.exec_driver_sql(
                """
                SELECT COUNT(*) FROM order_items
                WHERE restaurant_id IS NULL
                   OR restaurant_name IS NULL
                   OR restaurant_name = ''
                """
            ).scalar_one()
            if missing:
                raise RuntimeError(
                    "Could not backfill restaurant snapshots for "
                    f"{missing} order item(s)"
                )
            has_restaurant_foreign_key = connection.exec_driver_sql(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_constraint AS constraint_row
                    JOIN pg_attribute AS attribute_row
                      ON attribute_row.attrelid = constraint_row.conrelid
                     AND attribute_row.attnum = ANY(constraint_row.conkey)
                    WHERE constraint_row.conrelid = 'order_items'::regclass
                      AND constraint_row.contype = 'f'
                      AND attribute_row.attname = 'restaurant_id'
                )
                """
            ).scalar_one()
            if not has_restaurant_foreign_key:
                connection.exec_driver_sql(
                    "ALTER TABLE order_items "
                    "ADD CONSTRAINT fk_order_items_restaurant "
                    "FOREIGN KEY (restaurant_id) REFERENCES restaurants(id) "
                    "ON DELETE RESTRICT"
                )
            connection.exec_driver_sql(
                "ALTER TABLE order_items ALTER COLUMN restaurant_id SET NOT NULL"
            )
            connection.exec_driver_sql(
                "ALTER TABLE order_items ALTER COLUMN restaurant_name SET NOT NULL"
            )
            connection.exec_driver_sql(
                "ALTER TABLE carts DROP CONSTRAINT IF EXISTS "
                "uq_carts_user_restaurant"
            )
        return

    raise RuntimeError(
        f"Multi-restaurant schema migration does not support {dialect}"
    )


def ensure_order_lifecycle_schema(target_engine=engine) -> None:
    """Add nullable stage timestamps without changing historical order data."""
    additions = {
        "accepted_at": "DATETIME",
        "preparing_at": "DATETIME",
        "out_for_delivery_at": "DATETIME",
        "delivered_at": "DATETIME",
    }
    dialect = target_engine.dialect.name
    with target_engine.begin() as connection:
        if dialect == "sqlite":
            columns = _table_columns(connection, "orders")
            for name, definition in additions.items():
                if columns and name not in columns:
                    connection.exec_driver_sql(
                        f'ALTER TABLE "orders" ADD COLUMN "{name}" {definition}'
                    )
        elif dialect == "postgresql":
            columns = {
                column["name"]
                for column in inspect(connection).get_columns("orders")
            }
            if not columns:
                return
            for name in additions:
                connection.exec_driver_sql(
                    "ALTER TABLE orders "
                    f"ADD COLUMN IF NOT EXISTS {name} TIMESTAMP WITH TIME ZONE"
                )
        else:
            raise RuntimeError(
                f"Order lifecycle schema migration does not support {dialect}"
            )


def ensure_checkout_confirmation_schema(target_engine=engine) -> None:
    """Add budget-cap and approval state to existing checkout confirmations."""
    dialect = target_engine.dialect.name
    with target_engine.begin() as connection:
        if dialect == "sqlite":
            columns = _table_columns(connection, "checkout_confirmations")
            additions = {
                "requested_max_total": "INTEGER",
                "standard_confirmed": "BOOLEAN NOT NULL DEFAULT 0",
                "high_value_confirmed": "BOOLEAN NOT NULL DEFAULT 0",
            }
            for name, definition in additions.items():
                if columns and name not in columns:
                    connection.exec_driver_sql(
                        f'ALTER TABLE "checkout_confirmations" '
                        f'ADD COLUMN "{name}" {definition}'
                    )
        elif dialect == "postgresql":
            columns = {
                column["name"]
                for column in inspect(connection).get_columns(
                    "checkout_confirmations"
                )
            }
            additions = {
                "requested_max_total": "INTEGER",
                "standard_confirmed": "BOOLEAN NOT NULL DEFAULT FALSE",
                "high_value_confirmed": "BOOLEAN NOT NULL DEFAULT FALSE",
            }
            for name, definition in additions.items():
                if columns and name not in columns:
                    connection.exec_driver_sql(
                        "ALTER TABLE checkout_confirmations "
                        f"ADD COLUMN {name} {definition}"
                    )
        else:
            raise RuntimeError(
                "Checkout confirmation schema migration does not support "
                f"{dialect}"
            )


def ensure_user_budget_schema(target_engine=engine) -> None:
    """Allow zero-budget evaluation profiles on existing SQLite/PostgreSQL DBs."""
    dialect = target_engine.dialect.name
    with target_engine.connect() as connection:
        if dialect == "sqlite":
            row = connection.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE type = 'table' "
                "AND name = 'users'"
            ).first()
            if row is None or "default_budget > 0" not in row[0]:
                return

            from app.models.user import User

            connection.commit()
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.commit()
            try:
                with connection.begin():
                    create_sql = str(
                        CreateTable(User.__table__).compile(
                            dialect=connection.dialect
                        )
                    )
                    create_sql = create_sql.replace(
                        "CREATE TABLE users (",
                        "CREATE TABLE users_budget_migrating (",
                        1,
                    )
                    connection.exec_driver_sql(create_sql)
                    column_names = ", ".join(
                        f'"{column.name}"' for column in User.__table__.columns
                    )
                    connection.exec_driver_sql(
                        f"INSERT INTO users_budget_migrating ({column_names}) "
                        f"SELECT {column_names} FROM users"
                    )
                    connection.exec_driver_sql("DROP TABLE users")
                    connection.exec_driver_sql(
                        "ALTER TABLE users_budget_migrating RENAME TO users"
                    )
                    for index in User.__table__.indexes:
                        index.create(connection, checkfirst=True)
            finally:
                connection.exec_driver_sql("PRAGMA foreign_keys=ON")
                connection.commit()
        elif dialect == "postgresql":
            constraints = inspect(connection).get_check_constraints("users")
            budget_constraint = next(
                (
                    item
                    for item in constraints
                    if item["name"] == "ck_users_default_budget_positive"
                ),
                None,
            )
            if budget_constraint is None:
                return
            if ">=" in budget_constraint["sqltext"]:
                return
            with connection.begin():
                connection.exec_driver_sql(
                    "ALTER TABLE users DROP CONSTRAINT "
                    "ck_users_default_budget_positive"
                )
                connection.exec_driver_sql(
                    "ALTER TABLE users ADD CONSTRAINT "
                    "ck_users_default_budget_positive "
                    "CHECK (default_budget >= 0)"
                )
        else:
            raise RuntimeError(
                f"User budget schema migration does not support {dialect}"
            )


def initialize_database(target_engine=engine) -> None:
    ensure_sqlite_commerce_schema(target_engine)
    ensure_agent_schema(target_engine)
    Base.metadata.create_all(bind=target_engine)
    ensure_pending_claim_schema(target_engine)
    ensure_multi_restaurant_schema(target_engine)
    ensure_order_lifecycle_schema(target_engine)
    ensure_user_budget_schema(target_engine)
    ensure_checkout_confirmation_schema(target_engine)


def get_db() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session

