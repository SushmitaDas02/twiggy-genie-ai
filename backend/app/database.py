from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


settings = get_settings()
database_url = settings.resolved_database_url
connect_args = (
    {"check_same_thread": False}
    if database_url.drivername.startswith("sqlite")
    else {}
)
engine_options = {"pool_pre_ping": True}
if settings.is_production:
    engine_options.update(pool_size=5, max_overflow=2, pool_timeout=30)
engine = create_engine(
    database_url,
    connect_args=connect_args,
    **engine_options,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


POSTGRES_PENDING_CHECKOUT_MIGRATION = """
DO $migration$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = current_schema()
          AND table_name = 'pending_checkouts'
    ) THEN
        IF NOT EXISTS (
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = 'pending_checkouts'
              AND column_name = 'encrypted_confirmation_id'
        ) THEN
            ALTER TABLE pending_checkouts
                ADD COLUMN encrypted_confirmation_id TEXT;
        END IF;

        DELETE FROM pending_checkouts
        WHERE encrypted_confirmation_id IS NULL
          AND preview IS NOT NULL
          AND (preview::text)::jsonb ? 'confirmation_id';

        IF EXISTS (
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = 'pending_checkouts'
              AND column_name = 'confirmation_id'
        ) THEN
            DELETE FROM pending_checkouts
            WHERE confirmation_id IS NOT NULL;
            ALTER TABLE pending_checkouts
                DROP COLUMN confirmation_id;
        END IF;
    END IF;

    IF EXISTS (
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = current_schema()
          AND table_name = 'checkout_confirmations'
    ) AND NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'checkout_confirmations'
          AND column_name = 'high_value_acknowledged_at'
    ) THEN
        ALTER TABLE checkout_confirmations
            ADD COLUMN high_value_acknowledged_at TIMESTAMPTZ;
    END IF;

    IF EXISTS (
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = current_schema()
          AND table_name = 'users'
    ) THEN
        ALTER TABLE users ADD COLUMN IF NOT EXISTS lat DOUBLE PRECISION;
        ALTER TABLE users ADD COLUMN IF NOT EXISTS lng DOUBLE PRECISION;
        UPDATE users
        SET
            lat = CASE lower(city)
                WHEN 'bengaluru' THEN 12.9716
                WHEN 'mumbai' THEN 19.0760
                WHEN 'delhi' THEN 28.6139
                WHEN 'chennai' THEN 13.0827
                WHEN 'hyderabad' THEN 17.3850
                WHEN 'pune' THEN 18.5204
                ELSE lat
            END,
            lng = CASE lower(city)
                WHEN 'bengaluru' THEN 77.5946
                WHEN 'mumbai' THEN 72.8777
                WHEN 'delhi' THEN 77.2090
                WHEN 'chennai' THEN 80.2707
                WHEN 'hyderabad' THEN 78.4867
                WHEN 'pune' THEN 73.8567
                ELSE lng
            END
        WHERE lat IS NULL OR lng IS NULL;
    END IF;

    IF EXISTS (
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = current_schema()
          AND table_name = 'orders'
    ) THEN
        ALTER TABLE orders ADD COLUMN IF NOT EXISTS eta_minutes INTEGER;
    END IF;
END
$migration$;
"""


def ensure_postgresql_schema_compatibility(connection) -> None:
    connection.exec_driver_sql(POSTGRES_PENDING_CHECKOUT_MIGRATION)


def ensure_schema_compatibility() -> None:
    """Apply small compatibility migrations before metadata creation."""
    if engine.dialect.name == "postgresql":
        with engine.begin() as connection:
            ensure_postgresql_schema_compatibility(connection)
        return
    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as connection:
        table = connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='dishes'"
        ).first()
        if table is not None:
            columns = connection.exec_driver_sql("PRAGMA table_info(dishes)").all()
            if not any(column[1] == "is_available" for column in columns):
                connection.exec_driver_sql(
                    "ALTER TABLE dishes ADD COLUMN is_available BOOLEAN NOT NULL DEFAULT 1"
                )
        users_table = connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='users'"
        ).first()
        if users_table is not None:
            user_columns = connection.exec_driver_sql("PRAGMA table_info(users)").all()
            if not any(column[1] == "lat" for column in user_columns):
                connection.exec_driver_sql("ALTER TABLE users ADD COLUMN lat FLOAT")
            if not any(column[1] == "lng" for column in user_columns):
                connection.exec_driver_sql("ALTER TABLE users ADD COLUMN lng FLOAT")
            connection.exec_driver_sql(
                """
                UPDATE users
                SET lat = CASE lower(city)
                    WHEN 'bengaluru' THEN 12.9716
                    WHEN 'mumbai' THEN 19.0760
                    WHEN 'delhi' THEN 28.6139
                    WHEN 'chennai' THEN 13.0827
                    WHEN 'hyderabad' THEN 17.3850
                    WHEN 'pune' THEN 18.5204
                    ELSE lat
                END,
                lng = CASE lower(city)
                    WHEN 'bengaluru' THEN 77.5946
                    WHEN 'mumbai' THEN 72.8777
                    WHEN 'delhi' THEN 77.2090
                    WHEN 'chennai' THEN 80.2707
                    WHEN 'hyderabad' THEN 78.4867
                    WHEN 'pune' THEN 73.8567
                    ELSE lng
                END
                WHERE lat IS NULL OR lng IS NULL
                """
            )
        orders_table = connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='orders'"
        ).first()
        if orders_table is not None:
            order_columns = connection.exec_driver_sql("PRAGMA table_info(orders)").all()
            if not any(column[1] == "eta_minutes" for column in order_columns):
                connection.exec_driver_sql(
                    "ALTER TABLE orders ADD COLUMN eta_minutes INTEGER"
                )
        cart_table = connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='carts'"
        ).first()
        if cart_table is not None:
            cart_columns = connection.exec_driver_sql("PRAGMA table_info(carts)").all()
            if not any(column[1] == "version" for column in cart_columns):
                connection.exec_driver_sql(
                    "ALTER TABLE carts ADD COLUMN version INTEGER NOT NULL DEFAULT 1"
                )
        pending_table = connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='pending_checkouts'"
        ).first()
        if pending_table is not None:
            pending_columns = connection.exec_driver_sql(
                "PRAGMA table_info(pending_checkouts)"
            ).all()
            if not any(
                column[1] == "encrypted_confirmation_id"
                for column in pending_columns
            ):
                connection.exec_driver_sql(
                    "ALTER TABLE pending_checkouts "
                    "ADD COLUMN encrypted_confirmation_id TEXT"
                )
            pending_columns = connection.exec_driver_sql(
                "PRAGMA table_info(pending_checkouts)"
            ).all()
            if any(column[1] == "confirmation_id" for column in pending_columns):
                connection.exec_driver_sql(
                    "DELETE FROM pending_checkouts "
                    "WHERE confirmation_id IS NOT NULL "
                    "OR CAST(preview AS TEXT) LIKE '%confirmation_id%'"
                )
                try:
                    connection.exec_driver_sql(
                        "ALTER TABLE pending_checkouts "
                        "DROP COLUMN confirmation_id"
                    )
                except Exception:
                    connection.exec_driver_sql(
                        "CREATE TABLE pending_checkouts__migration "
                        "(id TEXT PRIMARY KEY, "
                        "user_id TEXT NOT NULL, "
                        "conversation_id TEXT NOT NULL UNIQUE, "
                        "confirmation_hash TEXT NOT NULL, "
                        "encrypted_confirmation_id TEXT, "
                        "preview JSON NOT NULL, "
                        "expires_at DATETIME NOT NULL, "
                        "created_at DATETIME NOT NULL)"
                    )
                    connection.exec_driver_sql(
                        "INSERT INTO pending_checkouts__migration "
                        "(id,user_id,conversation_id,confirmation_hash,"
                        "encrypted_confirmation_id,preview,expires_at,created_at) "
                        "SELECT id,user_id,conversation_id,confirmation_hash,"
                        "encrypted_confirmation_id,preview,expires_at,created_at "
                        "FROM pending_checkouts"
                    )
                    connection.exec_driver_sql("DROP TABLE pending_checkouts")
                    connection.exec_driver_sql(
                        "ALTER TABLE pending_checkouts__migration "
                        "RENAME TO pending_checkouts"
                    )
        confirmation_table = connection.exec_driver_sql(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name='checkout_confirmations'"
        ).first()
        if confirmation_table is not None:
            confirmation_columns = connection.exec_driver_sql(
                "PRAGMA table_info(checkout_confirmations)"
            ).all()
            if not any(
                column[1] == "high_value_acknowledged_at"
                for column in confirmation_columns
            ):
                connection.exec_driver_sql(
                    "ALTER TABLE checkout_confirmations "
                    "ADD COLUMN high_value_acknowledged_at DATETIME"
                )


def get_db() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session

