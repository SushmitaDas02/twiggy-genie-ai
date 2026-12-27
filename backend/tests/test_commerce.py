import pytest
from datetime import UTC, datetime, time, timedelta
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.dish import Dish
from app.models.order import Order
from app.models.restaurant import Restaurant
from app.models.user import User
from app.services.commerce_service import (
    advance_order_lifecycle,
    cancel_order,
    transition_order_status,
)
from app.services.commerce_service import preview_confirmed_order
from app.services.delivery_service import restaurant_accepting_orders


@pytest.fixture
def commerce_client(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "test-only-commerce-signing-secret")
    monkeypatch.setenv("APP_ENV", "development")
    from app.config import get_settings

    get_settings.cache_clear()
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    test_session = sessionmaker(bind=engine, expire_on_commit=False)
    with test_session.begin() as db:
        db.add_all(
            [
                Restaurant(
                    id="RTEST",
                    name="Test Kitchen",
                    city="Bengaluru",
                    cuisine="South Indian",
                    description="Test restaurant",
                    lat=12.1,
                    lng=77.1,
                    rating=4.5,
                    open_hours="10:00-22:00",
                    is_open=True,
                    price_band=2,
                ),
                Restaurant(
                    id="ROTHER",
                    name="Other Kitchen",
                    city="Mumbai",
                    cuisine="North Indian",
                    description="Other test restaurant",
                    lat=19.1,
                    lng=72.1,
                    rating=4.1,
                    open_hours="09:00-21:00",
                    is_open=True,
                    price_band=3,
                ),
                Restaurant(
                    id="RCLOSED",
                    name="Closed Kitchen",
                    city="Delhi",
                    cuisine="Fast Food",
                    description="Closed test restaurant",
                    lat=28.1,
                    lng=77.2,
                    rating=3.8,
                    open_hours="10:00-20:00",
                    is_open=False,
                    price_band=1,
                ),
                Dish(
                    id="DTEST",
                    restaurant_id="RTEST",
                    name="Masala Dosa",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=2,
                    allergens=[],
                    price=250,
                    prep_minutes=15,
                    rating=4.3,
                    is_available=True,
                ),
                Dish(
                    id="DOTHER",
                    restaurant_id="ROTHER",
                    name="Paneer Curry",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=3,
                    allergens=["milk"],
                    price=300,
                    prep_minutes=20,
                    rating=4.0,
                    is_available=True,
                ),
                Dish(
                    id="DCLOSED",
                    restaurant_id="RCLOSED",
                    name="Test Burger",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=1,
                    allergens=[],
                    price=180,
                    prep_minutes=10,
                    rating=3.5,
                    is_available=True,
                ),
            ]
        )

    def override_get_db():
        with test_session() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    app.state.test_session = test_session
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    del app.state.test_session
    engine.dispose()
    get_settings.cache_clear()


def signup(client: TestClient, email: str) -> dict:
    response = client.post(
        "/api/auth/signup",
        json={
            "name": "Commerce User",
            "email": email,
            "password": "SecurePassword123",
            "address": "42 Test Street",
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": [],
            "budget": 500,
        },
    )
    assert response.status_code == 201
    return response.json()


def headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_restaurant_search_filters_and_detail(commerce_client: TestClient):
    found = commerce_client.get("/api/restaurants", params={"search": "Test", "city": "Bengaluru", "cuisine": "South", "rating": 4, "vegetarian": True, "min_price": 2, "max_price": 2})
    assert found.status_code == 200
    assert found.json()["total"] == 1
    assert found.json()["items"][0]["id"] == "RTEST"
    assert found.json()["items"][0]["is_open"] is True
    assert commerce_client.get("/api/restaurants/RTEST").status_code == 200


def test_authenticated_restaurant_search_defaults_to_profile_city_and_eta(
    commerce_client: TestClient,
):
    auth = signup(commerce_client, "eta-search@example.com")
    response = commerce_client.get(
        "/api/restaurants",
        headers=headers(auth["access_token"]),
        params={"max_eta": 1000},
    )
    assert response.status_code == 200
    assert {item["city"] for item in response.json()["items"]} == {"Bengaluru"}
    assert isinstance(response.json()["items"][0]["eta_minutes"], int)


def test_restaurant_search_uses_one_bulk_dish_query_for_eta(commerce_client):
    test_session = app.state.test_session
    engine = test_session.kw["bind"]
    dish_selects = []

    def count_dish_selects(_connection, _cursor, statement, _parameters, _context, _many):
        if "FROM dishes" in statement:
            dish_selects.append(statement)

    event.listen(engine, "before_cursor_execute", count_dish_selects)
    try:
        response = commerce_client.get("/api/restaurants")
    finally:
        event.remove(engine, "before_cursor_execute", count_dish_selects)

    assert response.status_code == 200
    assert len(dish_selects) == 1


def test_overnight_restaurant_hours_are_supported():
    restaurant = Restaurant(
        id="ROVERNIGHT",
        name="Overnight Kitchen",
        city="Bengaluru",
        cuisine="Indian",
        description="Test",
        lat=12.9,
        lng=77.6,
        rating=4.0,
        open_hours="18:00-02:00",
        is_open=True,
        price_band=1,
    )
    assert restaurant_accepting_orders(restaurant, time(23, 0)) is True
    assert restaurant_accepting_orders(restaurant, time(1, 0)) is True
    assert restaurant_accepting_orders(restaurant, time(12, 0)) is False


def test_menu_filters_and_dish_validation(commerce_client: TestClient):
    menu = commerce_client.get("/api/restaurants/RTEST/menu", params={"veg_type": "veg", "category": "Dosa"})
    assert menu.status_code == 200
    assert menu.json()["total"] == 1
    assert commerce_client.get("/api/restaurants/RTEST/menu/DTEST").status_code == 200
    assert commerce_client.get("/api/restaurants/ROTHER/menu/DTEST").status_code == 404


def test_cart_add_update_remove_clear_and_invalid_quantity(commerce_client: TestClient):
    auth = signup(commerce_client, "cart@example.com")
    h = headers(auth["access_token"])
    assert commerce_client.post("/api/cart/items", headers=h, json={"dish_id": "DTEST", "quantity": 2}).status_code == 200
    updated = commerce_client.patch("/api/cart/items/DTEST", headers=h, json={"quantity": 3})
    assert updated.status_code == 200
    assert updated.json()["subtotal"] == 750
    assert commerce_client.patch("/api/cart/items/DTEST", headers=h, json={"quantity": 0}).status_code == 422
    assert commerce_client.delete("/api/cart/items/DTEST", headers=h).status_code == 200
    assert commerce_client.post("/api/cart/items", headers=h, json={"dish_id": "DTEST", "quantity": 1}).status_code == 200
    cleared = commerce_client.delete("/api/cart", headers=h)
    assert cleared.status_code == 200
    assert cleared.json()["items"] == []


def test_cart_and_checkout_revalidate_updated_diet_and_allergens(
    commerce_client: TestClient,
):
    auth = signup(commerce_client, "revalidate@example.com")
    h = headers(auth["access_token"])
    with commerce_client.app.state.test_session() as db:
        db.get(Dish, "DTEST").jain_friendly = False
        db.commit()

    added = commerce_client.post(
        "/api/cart/items",
        headers=h,
        json={"dish_id": "DTEST", "quantity": 1},
    )
    assert added.status_code == 200
    preview = commerce_client.post("/api/orders/preview", headers=h).json()

    with commerce_client.app.state.test_session() as db:
        db.get(User, auth["user"]["id"]).diet = "jain"
        db.commit()

    updated = commerce_client.patch(
        "/api/cart/items/DTEST",
        headers=h,
        json={"quantity": 2},
    )
    assert updated.status_code == 409
    assert "DIET_CONFLICT" in updated.json()["detail"]
    assert commerce_client.post("/api/orders/preview", headers=h).status_code == 409
    failed_order = commerce_client.post(
        "/api/orders",
        headers=h,
        json={
            "confirmation_id": preview["confirmation_id"],
            "confirmed": True,
        },
    )
    assert failed_order.status_code == 409
    assert commerce_client.get("/api/cart", headers=h).json()["items"]

    allergen_user = signup(commerce_client, "allergen-revalidate@example.com")
    allergen_headers = headers(allergen_user["access_token"])
    with commerce_client.app.state.test_session() as db:
        db.get(User, allergen_user["user"]["id"]).allergens = ["milk"]
        db.commit()
    blocked = commerce_client.post(
        "/api/cart/items",
        headers=allergen_headers,
        json={"dish_id": "DOTHER", "quantity": 1},
    )
    assert blocked.status_code == 409
    assert "ALLERGEN_CONFLICT" in blocked.json()["detail"]


def test_invalid_dish_mixed_restaurant_and_ownership(commerce_client: TestClient):
    first = signup(commerce_client, "first-cart@example.com")
    second = signup(commerce_client, "second-cart@example.com")
    h1 = headers(first["access_token"])
    h2 = headers(second["access_token"])
    assert commerce_client.post("/api/cart/items", headers=h1, json={"dish_id": "missing", "quantity": 1}).status_code == 404
    assert commerce_client.post("/api/cart/items", headers=h1, json={"dish_id": "DTEST", "quantity": 1}).status_code == 200
    assert commerce_client.post("/api/cart/items", headers=h1, json={"dish_id": "DOTHER", "quantity": 1}).status_code == 409
    second_cart = commerce_client.get("/api/cart", headers=h2)
    assert second_cart.status_code == 200
    assert second_cart.json()["items"] == []


def test_empty_closed_and_failed_checkout_keep_cart(commerce_client: TestClient):
    auth = signup(commerce_client, "order@example.com")
    h = headers(auth["access_token"])
    empty_preview = commerce_client.post("/api/orders/preview", headers=h)
    assert empty_preview.status_code == 400
    assert empty_preview.json()["detail"] == "Cart is empty"
    assert commerce_client.post("/api/orders", headers=h).status_code == 422
    assert commerce_client.post(
        "/api/cart/items",
        headers=h,
        json={"dish_id": "DCLOSED", "quantity": 1},
    ).status_code == 409
    commerce_client.post("/api/cart/items", headers=h, json={"dish_id": "DTEST", "quantity": 1})
    preview = commerce_client.post("/api/orders/preview", headers=h).json()
    with commerce_client.app.state.test_session() as db:
        closed = db.get(Restaurant, "RTEST")
        closed.is_open = False
        db.commit()
    assert commerce_client.post("/api/orders/preview", headers=h).status_code == 409
    failed_placement = commerce_client.post(
        "/api/orders",
        headers=h,
        json={
            "confirmation_id": preview["confirmation_id"],
            "confirmed": True,
        },
    )
    assert failed_placement.status_code == 409
    assert commerce_client.get("/api/cart", headers=h).json()["items"]


def test_lifecycle_simulator_advances_multiple_due_stages(commerce_client: TestClient):
    auth = signup(commerce_client, "lifecycle@example.com")
    h = headers(auth["access_token"])
    commerce_client.post(
        "/api/cart/items",
        headers=h,
        json={"dish_id": "DTEST", "quantity": 1},
    )
    preview = commerce_client.post("/api/orders/preview", headers=h).json()
    placed = commerce_client.post(
        "/api/orders",
        headers=h,
        json={"confirmation_id": preview["confirmation_id"], "confirmed": True},
    )
    order_id = placed.json()["id"]
    with commerce_client.app.state.test_session() as db:
        order = db.get(Order, order_id)
        backdated = datetime.now(UTC) - timedelta(seconds=30)
        order.created_at = backdated
        if order.status_history:
            order.status_history[0].changed_at = backdated
        db.commit()
        advanced = advance_order_lifecycle(db, order)
        db.commit()
        assert advanced == ["ACCEPTED", "PREPARING"]

    tracked = commerce_client.get(f"/api/orders/{order_id}/status", headers=h).json()
    assert tracked["status"] == "PREPARING"
    assert [item["status"] for item in tracked["status_history"]] == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
    ]
    with commerce_client.app.state.test_session() as db:
        db.get(Order, order_id).created_at = datetime.now(UTC) - timedelta(seconds=75)
        db.commit()
    events = commerce_client.get(
        f"/api/orders/{order_id}/events",
        headers=h,
    )
    assert events.status_code == 200
    assert "event: order_status" in events.text
    assert f'"id": "{order_id}"' in events.text
    assert '"status": "DELIVERED"' in events.text


def test_successful_order_snapshot_cart_clear_and_ownership(commerce_client: TestClient):
    first = signup(commerce_client, "first-order@example.com")
    second = signup(commerce_client, "second-order@example.com")
    h1 = headers(first["access_token"])
    h2 = headers(second["access_token"])
    commerce_client.post("/api/cart/items", headers=h1, json={"dish_id": "DTEST", "quantity": 2})
    preview = commerce_client.post("/api/orders/preview", headers=h1)
    assert preview.status_code == 200
    assert preview.json()["item_subtotal"] == 500
    assert preview.json()["final_total"] == 500
    confirmation_id = preview.json()["confirmation_id"]
    placed = commerce_client.post(
        "/api/orders",
        headers=h1,
        json={"confirmation_id": confirmation_id, "confirmed": True},
    )
    assert placed.status_code == 201
    order_id = placed.json()["id"]
    assert placed.json()["items"][0]["dish_name"] == "Masala Dosa"
    assert placed.json()["items"][0]["unit_price"] == 250
    assert commerce_client.get("/api/cart", headers=h1).json()["items"] == []

    with commerce_client.app.state.test_session() as db:
        dish = db.get(Dish, "DTEST")
        dish.price = 999
        db.commit()
        order = db.get(Order, order_id)
        assert order.items[0].unit_price == 250
        assert order.items[0].subtotal == 500
    assert commerce_client.get(f"/api/orders/{order_id}", headers=h2).status_code == 404
    assert commerce_client.post(f"/api/orders/{order_id}/cancel", headers=h2).status_code == 404


def test_saved_budget_requires_separate_acknowledgment(commerce_client: TestClient):
    auth = signup(commerce_client, "high-value@example.com")
    h = headers(auth["access_token"])
    commerce_client.post(
        "/api/cart/items",
        headers=h,
        json={"dish_id": "DTEST", "quantity": 3},
    )

    preview = commerce_client.post("/api/orders/preview", headers=h).json()
    assert preview["final_total"] == 750
    assert preview["requires_high_value_confirmation"] is True
    assert "saved budget" in preview["high_value_warning"]

    rejected = commerce_client.post(
        "/api/orders",
        headers=h,
        json={"confirmation_id": preview["confirmation_id"], "confirmed": True},
    )
    assert rejected.status_code == 409
    assert "HIGH_VALUE_CONFIRMATION_REQUIRED" in rejected.json()["detail"]
    assert commerce_client.get("/api/cart", headers=h).json()["items"]

    acknowledgment = commerce_client.post(
        "/api/orders/acknowledge-high-value",
        headers=h,
        json={
            "confirmation_id": preview["confirmation_id"],
            "acknowledged": True,
        },
    )
    assert acknowledgment.status_code == 200
    assert acknowledgment.json()["acknowledged"] is True

    placed = commerce_client.post(
        "/api/orders",
        headers=h,
        json={"confirmation_id": preview["confirmation_id"], "confirmed": True},
    )
    assert placed.status_code == 201
    assert commerce_client.get("/api/cart", headers=h).json()["items"] == []


def test_status_transitions_and_cancel_rules(commerce_client: TestClient):
    auth = signup(commerce_client, "status@example.com")
    h = headers(auth["access_token"])
    commerce_client.post("/api/cart/items", headers=h, json={"dish_id": "DTEST", "quantity": 1})
    with commerce_client.app.state.test_session() as db:
        user = db.get(User, auth["user"]["id"])
        _, confirmation_id = preview_confirmed_order(db, user)
        db.commit()
    placed = commerce_client.post(
        "/api/orders",
        headers=h,
        json={"confirmation_id": confirmation_id, "confirmed": True},
    )
    order_id = placed.json()["id"]
    assert commerce_client.get(f"/api/orders/{order_id}/status", headers=h).json()["status"] == "PLACED"

    with commerce_client.app.state.test_session() as db:
        order = db.get(Order, order_id)
        with pytest.raises(Exception):
            transition_order_status(db, order, "DELIVERED")
        transition_order_status(db, order, "ACCEPTED")
        transition_order_status(db, order, "PREPARING")
        transition_order_status(db, order, "OUT_FOR_DELIVERY")
        transition_order_status(db, order, "DELIVERED")
        with pytest.raises(Exception):
            cancel_order(db, order)


def test_stage_synced_eta_remaining_and_utc_timestamps(commerce_client: TestClient):
    auth = signup(commerce_client, "stage-eta@example.com")
    h = headers(auth["access_token"])
    commerce_client.post("/api/cart/items", headers=h, json={"dish_id": "DTEST", "quantity": 1})
    preview = commerce_client.post("/api/orders/preview", headers=h).json()
    placed = commerce_client.post(
        "/api/orders",
        headers=h,
        json={"confirmation_id": preview["confirmation_id"], "confirmed": True},
    ).json()
    order_id = placed["id"]
    base_eta = placed["eta_minutes"]
    assert base_eta is not None and base_eta > 0

    from app.services.commerce_service import serialize_order

    expected = [
        ("PLACED", base_eta),
        ("ACCEPTED", max(1, round(base_eta * 0.75))),
        ("PREPARING", max(1, round(base_eta * 0.50))),
        ("OUT_FOR_DELIVERY", max(1, round(base_eta * 0.20))),
        ("DELIVERED", 0),
    ]
    with commerce_client.app.state.test_session() as db:
        order = db.get(Order, order_id)
        for index, (stage, expected_remaining) in enumerate(expected):
            if index > 0:
                transition_order_status(db, order, stage)
            serialized = serialize_order(db, order)
            assert serialized["status"] == stage
            assert serialized["eta_remaining_minutes"] == expected_remaining
            assert serialized["created_at"].utcoffset() == timedelta(0)
            assert all(
                entry["changed_at"].utcoffset() == timedelta(0)
                for entry in serialized["status_history"]
            )
