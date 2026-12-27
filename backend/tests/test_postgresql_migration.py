from pathlib import Path
import tempfile

from sqlalchemy import create_engine, inspect, text

from app.database import (
    POSTGRES_PENDING_CHECKOUT_MIGRATION,
    ensure_postgresql_schema_compatibility,
)


class RecordingConnection:
    def __init__(self):
        self.statements = []

    def exec_driver_sql(self, statement):
        self.statements.append(statement)
        return self


def test_postgresql_migration_is_idempotent_and_conditional():
    assert "ADD COLUMN encrypted_confirmation_id TEXT" in (
        POSTGRES_PENDING_CHECKOUT_MIGRATION
    )
    assert "IF NOT EXISTS" in POSTGRES_PENDING_CHECKOUT_MIGRATION
    assert "(preview::text)::jsonb ? 'confirmation_id'" in (
        POSTGRES_PENDING_CHECKOUT_MIGRATION
    )
    assert "DELETE FROM pending_checkouts" in (
        POSTGRES_PENDING_CHECKOUT_MIGRATION
    )
    assert "DROP COLUMN confirmation_id" in (
        POSTGRES_PENDING_CHECKOUT_MIGRATION
    )
    assert "ADD COLUMN high_value_acknowledged_at TIMESTAMPTZ" in (
        POSTGRES_PENDING_CHECKOUT_MIGRATION
    )


def test_postgresql_migration_executes_once_per_startup_call():
    connection = RecordingConnection()
    ensure_postgresql_schema_compatibility(connection)
    ensure_postgresql_schema_compatibility(connection)

    assert connection.statements == [
        POSTGRES_PENDING_CHECKOUT_MIGRATION,
        POSTGRES_PENDING_CHECKOUT_MIGRATION,
    ]


def test_postgresql_migration_preserves_nonlegacy_records_in_sql():
    sql = POSTGRES_PENDING_CHECKOUT_MIGRATION
    delete_clause = sql.split("DELETE FROM pending_checkouts", 1)[1]
    assert "encrypted_confirmation_id IS NULL" in delete_clause
    assert "(preview::text)::jsonb ? 'confirmation_id'" in delete_clause
    assert "DELETE FROM users" not in sql
    assert "DELETE FROM restaurants" not in sql
    assert "DELETE FROM dishes" not in sql
    assert "DELETE FROM carts" not in sql
    assert "DELETE FROM orders" not in sql
    assert "DELETE FROM conversations" not in sql


def test_postgresql_migration_file_does_not_require_alembic():
    root = Path(__file__).resolve().parents[2]
    assert not (root / "alembic.ini").exists()
    assert not (root / "migrations").exists()


def test_sqlite_existing_pending_schema_is_upgraded_and_repeatable(monkeypatch):
    import app.database as database

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as temporary:
        database_path = temporary.name
    test_engine = create_engine(f"sqlite:///{database_path}")
    with test_engine.begin() as connection:
        connection.execute(text("CREATE TABLE dishes (id TEXT PRIMARY KEY)"))
        connection.execute(
            text("CREATE TABLE checkout_confirmations (id TEXT PRIMARY KEY)")
        )
        connection.execute(
            text(
                "CREATE TABLE pending_checkouts "
                "(id TEXT PRIMARY KEY, user_id TEXT, conversation_id TEXT, "
                "confirmation_hash TEXT, preview TEXT, expires_at DATETIME, "
                "created_at DATETIME)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO pending_checkouts "
                "(id,user_id,conversation_id,confirmation_hash,preview,expires_at,created_at) "
                "VALUES ('OLD','U1','C1','H1','{}',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
            )
        )

    original_engine = database.engine
    original_url = database.settings.database_url
    monkeypatch.setattr(database, "engine", test_engine)
    monkeypatch.setattr(database.settings, "database_url", f"sqlite:///{database_path}")
    try:
        database.ensure_schema_compatibility()
        database.ensure_schema_compatibility()
        columns = [
            column["name"]
            for column in inspect(test_engine).get_columns("pending_checkouts")
        ]
        confirmation_columns = [
            column["name"]
            for column in inspect(test_engine).get_columns("checkout_confirmations")
        ]
        with test_engine.connect() as connection:
            count = connection.execute(
                text("SELECT count(*) FROM pending_checkouts")
            ).scalar()
        assert "encrypted_confirmation_id" in columns
        assert "high_value_acknowledged_at" in confirmation_columns
        assert count == 1
    finally:
        monkeypatch.setattr(database, "engine", original_engine)
        monkeypatch.setattr(database.settings, "database_url", original_url)
        test_engine.dispose()
        Path(database_path).unlink(missing_ok=True)


def test_migration_runs_before_create_all_in_startup():
    main_path = Path(__file__).resolve().parents[2] / "backend" / "app" / "main.py"
    source = main_path.read_text(encoding="utf-8")
    compatibility_position = source.find("ensure_schema_compatibility()")
    create_all_position = source.find("Base.metadata.create_all")
    assert compatibility_position != -1
    assert create_all_position != -1
    assert compatibility_position < create_all_position
