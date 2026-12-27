from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.core.security import create_access_token
from app.database import Base, get_db
import app.main as main
from app.main import app
from app.models.user import User


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "test-only-signing-secret-not-for-production")
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(test_engine)
    test_session = sessionmaker(
        bind=test_engine,
        autoflush=False,
        expire_on_commit=False,
    )

    def override_get_db():
        with test_session() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.state.test_session = test_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    del app.state.test_session
    test_engine.dispose()
    get_settings.cache_clear()


def signup(client: TestClient, email: str = "test@example.com"):
    return client.post(
        "/api/auth/signup",
        json={
            "name": "Test User",
            "email": email,
            "password": "SecurePassword123",
            "address": "Example address",
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["peanuts"],
            "budget": 500,
        },
    )


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_successful_registration_hashes_password(client: TestClient):
    response = signup(client)

    assert response.status_code == 201
    payload = response.json()
    assert payload["token_type"] == "bearer"
    assert payload["user"]["email"] == "test@example.com"
    assert payload["user"]["allergens"] == ["peanuts"]
    assert payload["user"]["default_budget"] == 500
    assert payload["user"]["id"]
    with app.state.test_session() as db:
        user = db.scalar(select(User).where(User.email == "test@example.com"))
        assert user is not None
        assert user.password_hash != "SecurePassword123"
        assert user.password_hash.startswith("$argon2")


def test_duplicate_email_registration_is_rejected(client: TestClient):
    assert signup(client).status_code == 201
    response = signup(client)

    assert response.status_code == 409


def test_successful_login(client: TestClient):
    signup(client)

    response = client.post(
        "/api/auth/login",
        json={"email": "TEST@example.com", "password": "SecurePassword123"},
    )

    assert response.status_code == 200
    assert response.json()["access_token"]


def test_incorrect_password_is_rejected(client: TestClient):
    signup(client)

    response = client.post(
        "/api/auth/login",
        json={"email": "test@example.com", "password": "wrong-password"},
    )

    assert response.status_code == 401


def test_invalid_token_is_rejected(client: TestClient):
    response = client.get("/api/auth/me", headers=auth_header("not-a-jwt"))

    assert response.status_code == 401


def test_expired_token_is_rejected(client: TestClient):
    user = signup(client).json()["user"]
    expired = create_access_token(user["id"], expires_delta=timedelta(seconds=-1))

    response = client.get("/api/auth/me", headers=auth_header(expired))

    assert response.status_code == 401


def test_authenticated_user_can_read_own_profile(client: TestClient):
    created = signup(client).json()

    response = client.get(
        "/api/auth/me",
        headers=auth_header(created["access_token"]),
    )

    assert response.status_code == 200
    assert response.json()["id"] == created["user"]["id"]
    assert response.json()["city"] == "Bengaluru"


def test_authenticated_user_can_update_profile(client: TestClient):
    created = signup(client).json()

    response = client.put(
        "/api/auth/me",
        headers=auth_header(created["access_token"]),
        json={
            "diet": "jain",
            "allergens": ["tree nuts", "PEANUTS", "tree nuts"],
            "city": "Mysuru",
            "budget": 750,
        },
    )

    assert response.status_code == 200
    assert response.json()["diet"] == "jain"
    assert response.json()["allergens"] == ["tree nuts", "peanuts"]
    assert response.json()["city"] == "Mysuru"
    assert response.json()["default_budget"] == 750


def test_profile_updates_are_scoped_to_authenticated_user(client: TestClient):
    first = signup(client, "first@example.com").json()
    second = signup(client, "second@example.com").json()

    changed = client.put(
        "/api/auth/me",
        headers=auth_header(first["access_token"]),
        json={"name": "First Updated"},
    )
    second_profile = client.get(
        "/api/auth/me",
        headers=auth_header(second["access_token"]),
    )

    assert changed.status_code == 200
    assert changed.json()["id"] == first["user"]["id"]
    assert second_profile.json()["id"] == second["user"]["id"]
    assert second_profile.json()["name"] == "Test User"


def test_evaluation_token_endpoint_returns_contract(client: TestClient):
    response = client.post(
        "/api/eval/token",
        json={
            "diet": "veg",
            "allergens": ["peanuts"],
            "city": "Bengaluru",
            "budget": 500,
        },
    )

    assert response.status_code == 201
    assert set(response.json()) == {"token"}
    assert response.json()["token"]


def test_each_evaluation_request_creates_a_fresh_user(client: TestClient):
    body = {
        "diet": "jain",
        "allergens": ["sesame"],
        "city": "Pune",
        "budget": 650,
    }

    first = client.post("/api/eval/token", json=body).json()["token"]
    second = client.post("/api/eval/token", json=body).json()["token"]
    first_profile = client.get("/api/auth/me", headers=auth_header(first)).json()
    second_profile = client.get("/api/auth/me", headers=auth_header(second)).json()

    assert first_profile["id"] != second_profile["id"]
    assert first_profile["email"] != second_profile["email"]
    assert first_profile["diet"] == "jain"
    assert first_profile["allergens"] == ["sesame"]
    assert first_profile["city"] == "Pune"
    assert first_profile["default_budget"] == 650


def test_evaluation_token_defaults_optional_profile_fields(client: TestClient):
    response = client.post("/api/eval/token", json={})

    assert response.status_code == 201
    profile = client.get(
        "/api/auth/me",
        headers=auth_header(response.json()["token"]),
    ).json()
    assert profile["diet"] == "veg"
    assert profile["allergens"] == []
    assert profile["city"] == "Bengaluru"
    assert profile["default_budget"] == 2000
    assert profile["lat"] == pytest.approx(12.9716)
    assert profile["lng"] == pytest.approx(77.5946)


def test_evaluation_token_authenticates_against_me(client: TestClient):
    token = client.post(
        "/api/eval/token",
        json={
            "diet": "eggetarian",
            "allergens": [],
            "city": "Delhi",
            "budget": 800,
        },
    ).json()["token"]

    response = client.get("/api/auth/me", headers=auth_header(token))

    assert response.status_code == 200
    assert response.json()["diet"] == "eggetarian"
    assert response.json()["city"] == "Delhi"


def test_profile_validation_rejects_invalid_diet_and_budget(client: TestClient):
    response = client.post(
        "/api/eval/token",
        json={"diet": "vegan-ish", "allergens": [], "city": "Delhi", "budget": -1},
    )

    assert response.status_code == 422


def test_health_readiness_checks_database_and_cors_preflight(client: TestClient):
    cors_middleware = next(
        middleware
        for middleware in app.user_middleware
        if middleware.cls.__name__ == "CORSMiddleware"
    )
    allowed_origin = cors_middleware.kwargs["allow_origins"][0]
    ready = client.get("/api/health/ready")
    preflight = client.options(
        "/api/chat/stream",
        headers={
            "Origin": allowed_origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "database": "ok"}
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == allowed_origin
    assert "authorization" in preflight.headers["access-control-allow-headers"].lower()


def test_health_readiness_returns_generic_error_when_database_is_unavailable(
    client: TestClient,
    monkeypatch,
):
    def fail_connection():
        raise SQLAlchemyError("connection details must not be exposed")

    monkeypatch.setattr(main, "check_database_connection", fail_connection)

    response = client.get("/api/health/ready")

    assert response.status_code == 503
    assert response.json() == {"detail": "Database is not ready"}
