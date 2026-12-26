from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


settings = get_settings()
connect_args = (
    {"check_same_thread": False}
    if settings.database_url.startswith("sqlite")
    else {}
)
engine = create_engine(settings.database_url, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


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


def get_db() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session

