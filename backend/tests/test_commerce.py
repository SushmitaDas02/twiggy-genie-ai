import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.database import Base, get_db
from app.main import app as fastapi_app
import app.models  # noqa: F401
from app.models.dish import Dish
from app.models.cart import Cart
from app.models.order import Order, OrderItem
from app.models.restaurant import Restaurant
from app.models.conversation import Conversation, PendingCheckout
from app.schemas.commerce import OrderStatus
from app.services.errors import CommerceError
from app.services.order_service import transition_order_status
from app.agent.pending import PendingCheckoutEncryption, PendingCheckoutStore


DATASET_DIR = Path(__file__).resolve().parents[2] / "dataset"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "test-only-signing-secret-not-for-production")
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

    restaurants = json.loads(
        (DATASET_DIR / "restaurants.json").read_text(encoding="utf-8")
    )
    dishes = json.loads(
        (DATASET_DIR / "dishes.json").read_text(encoding="utf-8")
    )
    with test_session.begin() as db:
        db.add_all(
            [
                Restaurant(
                    id=item["id"],
                    name=item["name"],
                    city=item["city"],
                    cuisine=item["cuisine"],
                    description=item["description"],
                    lat=item["lat"],
                    lng=item["lng"],
                    rating=item["rating"],
                    open_hours=item["open_hours"],
                    is_open=item["is_open"],
                    price_band=item["price_band"],
                )
                for item in restaurants
            ]
        )
        db.flush()
        db.add_all(
            [
                Dish(
                    id=item["id"],
                    restaurant_id=item["restaurant_id"],
                    name=item["name"],
                    veg_type=item["veg_type"],
                    jain_friendly=item["jain_friendly"],
                    spice_level=item["spice_level"],
                    allergens=item["allergens"],
                    price=item["price"],
                    prep_minutes=item["prep_minutes"],
                    rating=item["rating"],
                )
                for item in dishes
            ]
        )

    def override_get_db():
        with test_session() as db:
            yield db

    fastapi_app.dependency_overrides[get_db] = override_get_db
    fastapi_app.state.test_session = test_session
    with TestClient(fastapi_app) as test_client:
        yield test_client
    fastapi_app.dependency_overrides.clear()
    del fastapi_app.state.test_session
    test_engine.dispose()
    get_settings.cache_clear()


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def create_user(client: TestClient, email: str):
    response = client.post(
        "/api/auth/signup",
        json={
            "name": "Commerce User",
            "email": email,
            "password": "SecurePassword123",
            "address": "123 Test Street",
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": [],
            "budget": 500,
        },
    )
    assert response.status_code == 201
    return response.json()


def add_item(client: TestClient, token: str, dish_id: str, quantity: int = 1):
    return client.post(
        "/api/cart/items",
        headers=auth_header(token),
        json={"dish_id": dish_id, "quantity": quantity},
    )


def test_restaurant_search_filters_and_pagination(client: TestClient):
    response = client.get(
        "/api/restaurants",
        params={
            "city": "Bengaluru",
            "cuisine": "South Indian",
            "min_rating": 4,
            "vegetarian": True,
            "price_min": 1,
            "price_max": 4,
            "page": 1,
            "page_size": 5,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["page"] == 1
    assert payload["page_size"] == 5
    assert payload["items"]
    assert all(item["city"] == "Bengaluru" for item in payload["items"])
    assert all(item["cuisine"] == "South Indian" for item in payload["items"])
    assert all(item["rating"] >= 4 for item in payload["items"])

    search = client.get("/api/restaurants", params={"search": "Chaat Hub 1"})
    assert search.status_code == 200
    assert search.json()["items"][0]["id"] == "R001"


def test_restaurant_detail_and_unknown_restaurant(client: TestClient):
    response = client.get("/api/restaurants/R001")

    assert response.status_code == 200
    assert response.json()["id"] == "R001"
    assert response.json()["price_band"] == 2
    assert client.get("/api/restaurants/R999").status_code == 404


def test_menu_filters_specific_dish_and_restaurant_membership(client: TestClient):
    menu = client.get(
        "/api/restaurants/R001/menu",
        params={"veg_type": "veg", "category": "Masala"},
    )
    dish = client.get("/api/restaurants/R001/menu/D0001")
    wrong_restaurant = client.get("/api/restaurants/R002/menu/D0001")

    assert menu.status_code == 200
    assert menu.json()
    assert all(item["veg_type"] == "veg" for item in menu.json())
    assert all("Masala" in item["name"] for item in menu.json())
    assert dish.status_code == 200
    assert dish.json()["id"] == "D0001"
    assert dish.json()["available"] is True
    assert wrong_restaurant.status_code == 404


def test_add_update_remove_and_clear_cart(client: TestClient):
    token = create_user(client, "cart@example.com")["access_token"]
    headers = auth_header(token)

    added = add_item(client, token, "D0001", 2)
    updated = client.patch(
        "/api/cart/items/D0001",
        headers=headers,
        json={"quantity": 3},
    )
    removed = client.delete("/api/cart/items/D0001", headers=headers)
    added_again = add_item(client, token, "D0001")
    cleared = client.delete("/api/cart", headers=headers)
    viewed = client.get("/api/cart", headers=headers)

    assert added.status_code == 200
    assert added.json()["subtotal"] == 686
    assert updated.status_code == 200
    assert updated.json()["items"][0]["quantity"] == 3
    assert updated.json()["subtotal"] == 1029
    assert removed.status_code == 200
    assert removed.json()["items"] == []
    with fastapi_app.state.test_session() as db:
        assert db.scalar(select(Cart.restaurant_id)) is None
    assert added_again.status_code == 200, added_again.text
    assert cleared.status_code == 200
    assert viewed.json()["items"] == []


def test_invalid_dish_and_quantity_are_rejected(client: TestClient):
    token = create_user(client, "invalid@example.com")["access_token"]

    invalid_dish = add_item(client, token, "D9999")
    invalid_quantity = add_item(client, token, "D0001", 0)
    unavailable_dish = add_item(client, token, "D0301")

    assert invalid_dish.status_code == 404
    assert invalid_quantity.status_code == 422
    assert unavailable_dish.status_code == 409


def test_mixed_restaurant_cart_is_rejected(client: TestClient):
    token = create_user(client, "mixed@example.com")["access_token"]

    assert add_item(client, token, "D0001").status_code == 200
    response = add_item(client, token, "D0026")

    assert response.status_code == 409
    assert "another restaurant" in response.json()["detail"]


def test_cart_ownership_is_isolated(client: TestClient):
    first = create_user(client, "first-cart@example.com")
    second = create_user(client, "second-cart@example.com")
    assert add_item(client, first["access_token"], "D0001").status_code == 200

    response = client.get(
        "/api/cart",
        headers=auth_header(second["access_token"]),
    )

    assert response.status_code == 200
    assert response.json()["items"] == []


def test_rest_cart_mutation_invalidates_agent_pending(client: TestClient):
    user = create_user(client, "pending-cart@example.com")
    token = user["access_token"]
    headers = auth_header(token)

    with fastapi_app.state.test_session() as db:
        db.add(
            Conversation(
                id="conversation-id",
                user_id=user["user"]["id"],
            )
        )
        db.commit()
        store = PendingCheckoutStore(
            PendingCheckoutEncryption(Fernet.generate_key().decode("ascii"))
        )
        pending = store.create(
            db,
            user_id=user["user"]["id"],
            conversation_id="conversation-id",
            confirmation_id="raw-confirmation",
            preview={
                "restaurant_id": "R001",
                "delivery_address": "123 Test Street",
                "items": [],
                "item_subtotal": 0,
                "delivery_fee": 0,
                "final_total": 0,
            },
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
        )
        store.claim_for_placement(
            db,
            pending=pending,
            user_id=user["user"]["id"],
            conversation_id="conversation-id",
        )
        pending_id = pending.id

    mutation = client.post(
        "/api/cart/items",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert mutation.status_code == 200

    with fastapi_app.state.test_session() as db:
        pending = db.get(PendingCheckout, pending_id)
        assert pending is not None
        assert pending.invalidated_at is not None
        assert pending.claim_state == "INVALIDATED"


@pytest.mark.parametrize(
    "operation",
    ["quantity", "remove", "clear", "address"],
)
def test_rest_cart_and_address_changes_invalidate_agent_pending(
    client: TestClient,
    operation: str,
):
    user = create_user(client, f"pending-{operation}@example.com")
    token = user["access_token"]
    headers = auth_header(token)
    if operation in {"quantity", "remove", "clear"}:
        assert client.post(
            "/api/cart/items",
            headers=headers,
            json={"dish_id": "D0001", "quantity": 1},
        ).status_code == 200

    conversation_id = f"conversation-{operation}"
    with fastapi_app.state.test_session() as db:
        db.add(
            Conversation(
                id=conversation_id,
                user_id=user["user"]["id"],
            )
        )
        db.commit()
        store = PendingCheckoutStore(
            PendingCheckoutEncryption(Fernet.generate_key().decode("ascii"))
        )
        pending = store.create(
            db,
            user_id=user["user"]["id"],
            conversation_id=conversation_id,
            confirmation_id=f"raw-{operation}",
            preview={
                "restaurant_id": "R001",
                "delivery_address": "123 Test Street",
                "items": [],
                "item_subtotal": 0,
                "delivery_fee": 0,
                "final_total": 0,
            },
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
        )
        store.claim_for_placement(
            db,
            pending=pending,
            user_id=user["user"]["id"],
            conversation_id=conversation_id,
        )
        pending_id = pending.id

    if operation == "quantity":
        response = client.patch(
            "/api/cart/items/D0001",
            headers=headers,
            json={"quantity": 2},
        )
    elif operation == "remove":
        response = client.delete(
            "/api/cart/items/D0001",
            headers=headers,
        )
    elif operation == "clear":
        response = client.delete("/api/cart", headers=headers)
    else:
        response = client.put(
            "/api/auth/me",
            headers=headers,
            json={"address": "Changed address"},
        )

    assert response.status_code == 200
    with fastapi_app.state.test_session() as db:
        pending = db.get(PendingCheckout, pending_id)
        assert pending is not None
        db.refresh(pending)
        assert pending.invalidated_at is not None
        assert pending.claim_state == "INVALIDATED"


def test_empty_cart_preview_is_rejected(client: TestClient):
    token = create_user(client, "empty@example.com")["access_token"]

    response = client.post(
        "/api/orders/preview",
        headers=auth_header(token),
        json={},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Cart is empty"


def test_successful_order_placement_clears_cart_and_snapshots_prices(client: TestClient):
    token = create_user(client, "order@example.com")["access_token"]
    headers = auth_header(token)
    assert add_item(client, token, "D0001", 2).status_code == 200

    preview = client.post(
        "/api/orders/preview",
        headers=headers,
        json={"address": "456 Preview Street"},
    )
    placed = client.post(
        "/api/orders",
        headers=headers,
        json={"address": "456 Preview Street"},
    )
    cart = client.get("/api/cart", headers=headers)

    assert preview.status_code == 200
    assert preview.json()["item_subtotal"] == 686
    assert preview.json()["final_total"] == 686
    assert placed.status_code == 201
    assert placed.json()["status"] == "PLACED"
    assert placed.json()["items"][0]["price"] == 343
    assert placed.json()["items"][0]["subtotal"] == 686
    assert cart.json()["items"] == []

    with fastapi_app.state.test_session() as db:
        dish = db.get(Dish, "D0001")
        assert dish is not None
        dish.price = 999
        db.commit()

    order = client.get(
        f"/api/orders/{placed.json()['id']}",
        headers=headers,
    )
    assert order.json()["items"][0]["price"] == 343


def test_checkout_recalculates_price_changed_after_cart_addition(client: TestClient):
    token = create_user(client, "price-change@example.com")["access_token"]
    headers = auth_header(token)
    assert add_item(client, token, "D0001").status_code == 200

    with fastapi_app.state.test_session() as db:
        dish = db.get(Dish, "D0001")
        assert dish is not None
        dish.price = 400
        db.commit()

    preview = client.post("/api/orders/preview", headers=headers, json={})
    placed = client.post("/api/orders", headers=headers, json={})

    assert preview.status_code == 200
    assert preview.json()["item_subtotal"] == 400
    assert placed.status_code == 201
    assert placed.json()["item_subtotal"] == 400
    assert placed.json()["items"][0]["price"] == 400


def test_duplicate_order_submission_does_not_create_second_order(client: TestClient):
    token = create_user(client, "duplicate@example.com")["access_token"]
    headers = auth_header(token)
    assert add_item(client, token, "D0001").status_code == 200

    first = client.post("/api/orders", headers=headers, json={})
    second = client.post("/api/orders", headers=headers, json={})

    assert first.status_code == 201
    assert second.status_code == 400
    assert second.json()["detail"] == "Cart is empty"


def test_database_rejects_inconsistent_order_snapshots(client: TestClient):
    user = create_user(client, "snapshot-integrity@example.com")["user"]

    with fastapi_app.state.test_session() as db:
        db.add(
            Order(
                id="snapshot-order",
                user_id=user["id"],
                restaurant_id="R001",
                status="PLACED",
                item_subtotal=100,
                delivery_fee=0,
                final_total=101,
                delivery_address="Test address",
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        order = Order(
            id="snapshot-order",
            user_id=user["id"],
            restaurant_id="R001",
            status="PLACED",
            item_subtotal=100,
            delivery_fee=0,
            final_total=100,
            delivery_address="Test address",
        )
        db.add(order)
        db.flush()
        db.add(
            OrderItem(
                order_id=order.id,
                dish_id="D0001",
                name="Test dish",
                price=50,
                quantity=2,
                subtotal=101,
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()


def test_list_track_and_cancel_current_users_order(client: TestClient):
    token = create_user(client, "cancel@example.com")["access_token"]
    headers = auth_header(token)
    assert add_item(client, token, "D0001").status_code == 200
    placed = client.post("/api/orders", headers=headers, json={})
    order_id = placed.json()["id"]

    listed = client.get("/api/orders", headers=headers)
    tracked = client.get(f"/api/orders/{order_id}/track", headers=headers)
    cancelled = client.post(f"/api/orders/{order_id}/cancel", headers=headers)

    assert placed.status_code == 201
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert tracked.status_code == 200
    assert tracked.json()["status"] == "PLACED"
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"


def test_failed_closed_restaurant_placement_does_not_clear_cart(client: TestClient):
    token = create_user(client, "closed@example.com")["access_token"]
    headers = auth_header(token)
    assert add_item(client, token, "D0001").status_code == 200

    with fastapi_app.state.test_session() as db:
        restaurant = db.get(Restaurant, "R001")
        assert restaurant is not None
        restaurant.is_open = False
        db.commit()

    placed = client.post("/api/orders", headers=headers, json={})
    cart = client.get("/api/cart", headers=headers)

    assert placed.status_code == 409
    assert cart.json()["items"][0]["dish_id"] == "D0001"


def test_valid_and_invalid_status_transitions(client: TestClient):
    token = create_user(client, "status@example.com")["access_token"]
    headers = auth_header(token)
    assert add_item(client, token, "D0001").status_code == 200
    order_id = client.post("/api/orders", headers=headers, json={}).json()["id"]

    with fastapi_app.state.test_session() as db:
        order = db.scalar(select(Order).where(Order.id == order_id))
        assert order is not None
        with pytest.raises(CommerceError) as invalid:
            transition_order_status(
                db,
                order=order,
                next_status=OrderStatus.PREPARING,
            )
        assert invalid.value.status_code == 409

        transitioned = transition_order_status(
            db,
            order=order,
            next_status=OrderStatus.ACCEPTED,
        )
        assert transitioned.status == OrderStatus.ACCEPTED


def test_user_cannot_access_or_cancel_another_users_order(client: TestClient):
    first = create_user(client, "owner@example.com")
    second = create_user(client, "other@example.com")
    assert add_item(client, first["access_token"], "D0001").status_code == 200
    order_id = client.post(
        "/api/orders",
        headers=auth_header(first["access_token"]),
        json={},
    ).json()["id"]

    read = client.get(
        f"/api/orders/{order_id}",
        headers=auth_header(second["access_token"]),
    )
    cancel = client.post(
        f"/api/orders/{order_id}/cancel",
        headers=auth_header(second["access_token"]),
    )

    assert read.status_code == 404
    assert cancel.status_code == 404


def test_delivered_order_cannot_be_cancelled(client: TestClient):
    token = create_user(client, "delivered@example.com")["access_token"]
    headers = auth_header(token)
    assert add_item(client, token, "D0001").status_code == 200
    order_id = client.post("/api/orders", headers=headers, json={}).json()["id"]

    with fastapi_app.state.test_session() as db:
        order = db.scalar(select(Order).where(Order.id == order_id))
        assert order is not None
        for status in (
            OrderStatus.ACCEPTED,
            OrderStatus.PREPARING,
            OrderStatus.OUT_FOR_DELIVERY,
            OrderStatus.DELIVERED,
        ):
            transition_order_status(db, order=order, next_status=status)

    cancelled = client.post(
        f"/api/orders/{order_id}/cancel",
        headers=headers,
    )
    assert cancelled.status_code == 409
