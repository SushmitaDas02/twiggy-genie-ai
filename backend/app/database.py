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


def get_db() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session

