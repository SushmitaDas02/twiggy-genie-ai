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
from app.models.confirmation import CheckoutConfirmation
from app.models.order import Order, OrderItem
from app.models.restaurant import Restaurant
from app.models.conversation import Conversation, PendingCheckout
from app.schemas.commerce import OrderStatus
from app.services import order_service
from app.services.errors import CommerceError
from app.services.confirmation_service import hash_confirmation_id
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


def place_order_with_confirmation(
    client: TestClient,
    token: str,
    *,
    address: str | None = None,
):
    headers = auth_header(token)
    preview = client.post(
        "/api/orders/preview",
        headers=headers,
        json={"address": address} if address else {},
    )
    if preview.status_code != 200:
        return preview

    confirmation_id = preview.json()["confirmation_id"]
    approval_payload = {
        "confirmation_id": confirmation_id,
        "approval_type": "standard",
        "confirmed": True,
    }
    approval = client.post(
        "/api/orders/confirm",
        headers=headers,
        json=approval_payload,
    )
    if approval.status_code != 200:
        return approval
    if preview.json()["requires_high_value_approval"]:
        high_value = client.post(
            "/api/orders/confirm",
            headers=headers,
            json={**approval_payload, "approval_type": "high_value"},
        )
        if high_value.status_code != 200:
            return high_value

    return client.post(
        "/api/orders",
        headers=headers,
        json={
            "confirmation_id": confirmation_id,
            "confirmed": True,
            "address": address,
        },
    )


def update_profile(client: TestClient, token: str, **fields):
    return client.put(
        "/api/auth/me",
        headers=auth_header(token),
        json=fields,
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

    partial_city = client.get("/api/restaurants", params={"city": "Beng"})
    assert partial_city.status_code == 200
    assert partial_city.json()["items"]
    assert all(
        "beng" in item["city"].casefold()
        for item in partial_city.json()["items"]
    )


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


def test_vegetarian_profile_allows_veg_and_rejects_egg_chicken_and_fish(
    client: TestClient,
):
    token = create_user(client, "vegetarian-guardrail@example.com")["access_token"]

    vegetarian = add_item(client, token, "D0001")
    egg = add_item(client, token, "D0056")
    chicken = add_item(client, token, "D0002")
    fish = add_item(client, token, "D0352")
    cart = client.get("/api/cart", headers=auth_header(token))

    assert vegetarian.status_code == 200
    assert vegetarian.json()["items"][0]["dietary_allowed"] is True
    assert egg.status_code == 409
    assert "profile diet preference is Vegetarian" in egg.json()["detail"]["message"]
    assert "Egg-containing" in egg.json()["detail"]["message"]
    assert egg.json()["detail"]["rejection"]["code"] == "DIET_CONFLICT"
    assert len(egg.json()["detail"]["rejection"]["alternatives"]) <= 3
    assert chicken.status_code == 409
    assert "Non-Vegetarian" in chicken.json()["detail"]["message"]
    alternatives = chicken.json()["detail"]["rejection"]["alternatives"]
    assert alternatives
    assert all(
        alternative["veg_type"] == "veg"
        and alternative["price"] <= 500
        for alternative in alternatives
    )
    assert fish.status_code == 409
    assert "Non-Vegetarian" in fish.json()["detail"]["message"]
    assert [(item["dish_id"], item["quantity"]) for item in cart.json()["items"]] == [
        ("D0001", 1)
    ]


def test_eggetarian_profile_allows_verified_egg_but_not_nonvegetarian(
    client: TestClient,
):
    token = create_user(client, "eggetarian-guardrail@example.com")["access_token"]
    changed = update_profile(client, token, diet="eggetarian")

    egg = add_item(client, token, "D0056")
    chicken = add_item(client, token, "D0002")

    assert changed.status_code == 200
    assert egg.status_code == 200
    assert egg.json()["items"][0]["dish_id"] == "D0056"
    assert chicken.status_code == 409
    assert "Eggetarian" in chicken.json()["detail"]["message"]


def test_unknown_dish_classification_is_rejected(client: TestClient):
    token = create_user(client, "unknown-classification@example.com")["access_token"]
    with fastapi_app.state.test_session() as db:
        dish = db.get(Dish, "D0001")
        assert dish is not None
        dish.veg_type = "uncertain"
        db.commit()

    rejected = add_item(client, token, "D0001")

    assert rejected.status_code == 409
    assert "classification is missing or unverified" in rejected.json()["detail"]["message"]
    assert rejected.json()["detail"]["rejection"]["alternatives"]
    assert client.get("/api/cart", headers=auth_header(token)).json()["items"] == []


def test_allergen_is_reported_and_blocks_an_eggetarian_dish(client: TestClient):
    token = create_user(client, "allergen-guardrail@example.com")["access_token"]
    changed = update_profile(
        client,
        token,
        diet="eggetarian",
        allergens=["egg"],
    )

    blocked = add_item(client, token, "D0056")
    cart = client.get("/api/cart", headers=auth_header(token))

    assert changed.status_code == 200
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["message"] == (
        "This dish cannot be added because it contains an allergen in your "
        "profile: egg."
    )
    assert blocked.json()["detail"]["rejection"]["allergens"] == ["egg"]
    assert all(
        "egg" not in alternative["allergens"]
        for alternative in blocked.json()["detail"]["rejection"]["alternatives"]
    )
    assert cart.json()["items"] == []


def test_jain_profile_requires_verified_vegetarian_jain_compatible_dish(
    client: TestClient,
):
    token = create_user(client, "jain-guardrail@example.com")["access_token"]
    changed = update_profile(client, token, diet="jain")

    allowed = add_item(client, token, "D0005")
    not_jain_verified = add_item(client, token, "D0001")
    nonvegetarian = add_item(client, token, "D0002")

    assert changed.status_code == 200
    assert allowed.status_code == 200
    assert not_jain_verified.status_code == 409
    assert "not verified as Jain-compatible" in not_jain_verified.json()["detail"]["message"]
    assert nonvegetarian.status_code == 409
    assert len(
        client.get("/api/cart", headers=auth_header(token)).json()["items"]
    ) == 1


def test_profile_change_revalidates_existing_cart_before_mutation_and_checkout(
    client: TestClient,
):
    token = create_user(client, "changed-diet-cart@example.com")["access_token"]
    assert update_profile(client, token, diet="nonveg").status_code == 200
    assert add_item(client, token, "D0002").status_code == 200
    assert update_profile(client, token, diet="veg").status_code == 200
    headers = auth_header(token)

    cart = client.get("/api/cart", headers=headers)
    update_quantity = client.patch(
        "/api/cart/items/D0002",
        headers=headers,
        json={"quantity": 2},
    )
    preview = client.post("/api/orders/preview", headers=headers, json={})
    placement = place_order_with_confirmation(client, token)
    unchanged_cart = client.get("/api/cart", headers=headers)

    assert cart.status_code == 200
    assert cart.json()["items"][0]["dietary_allowed"] is False
    assert "Vegetarian" in cart.json()["items"][0]["dietary_issue"]
    assert update_quantity.status_code == 409
    assert preview.status_code == 409
    assert placement.status_code == 409
    assert unchanged_cart.json()["items"][0]["quantity"] == 1
    with fastapi_app.state.test_session() as db:
        assert db.scalar(select(Order.id)) is None


def test_changing_one_users_diet_does_not_change_another_users_cart(
    client: TestClient,
):
    first = create_user(client, "first-diet@example.com")
    second = create_user(client, "second-diet@example.com")
    first_token = first["access_token"]
    second_token = second["access_token"]
    assert update_profile(client, first_token, diet="nonveg").status_code == 200
    assert add_item(client, first_token, "D0002").status_code == 200
    assert add_item(client, second_token, "D0001").status_code == 200

    assert update_profile(client, first_token, diet="veg").status_code == 200
    first_cart = client.get("/api/cart", headers=auth_header(first_token)).json()
    second_cart = client.get("/api/cart", headers=auth_header(second_token)).json()

    assert first_cart["items"][0]["dietary_allowed"] is False
    assert second_cart["items"][0]["dietary_allowed"] is True
    assert second_cart["items"][0]["dish_id"] == "D0001"


def test_profile_budget_is_soft_and_requested_max_total_is_enforced(
    client: TestClient,
):
    over_budget_user = create_user(client, "soft-budget@example.com")
    capped_user = create_user(client, "hard-cap@example.com")
    over_budget_token = over_budget_user["access_token"]
    capped_token = capped_user["access_token"]
    with fastapi_app.state.test_session.begin() as db:
        db.get(Dish, "D0001").price = 600

    over_budget_add = add_item(client, over_budget_token, "D0001")
    over_budget_cart = client.get(
        "/api/cart",
        headers=auth_header(over_budget_token),
    ).json()
    assert over_budget_add.status_code == 200
    assert over_budget_cart["profile_budget"] == 500
    assert over_budget_cart["item_subtotal"] == 600
    assert over_budget_cart["final_total"] == 600
    assert over_budget_cart["within_budget"] is False
    assert over_budget_cart["budget_delta"] == 100
    assert over_budget_cart["items"][0]["over_profile_budget"] is True

    rejected = client.post(
        "/api/cart/items",
        headers=auth_header(capped_token),
        json={"dish_id": "D0001", "quantity": 1, "max_total": 500},
    )
    unchanged = client.get("/api/cart", headers=auth_header(capped_token)).json()
    accepted_with_override = client.post(
        "/api/cart/items",
        headers=auth_header(capped_token),
        json={"dish_id": "D0001", "quantity": 1, "max_total": 600},
    )
    preview = client.post(
        "/api/orders/preview",
        headers=auth_header(capped_token),
        json={"max_total": 600},
    )

    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "MAX_TOTAL_EXCEEDED"
    assert unchanged["items"] == []
    assert accepted_with_override.status_code == 200
    assert accepted_with_override.json()["within_budget"] is False
    assert accepted_with_override.json()["within_requested_cap"] is True
    assert preview.status_code == 200
    assert preview.json()["profile_budget"] == 500
    assert preview.json()["requested_max_total"] == 600
    assert preview.json()["within_budget"] is False
    assert preview.json()["within_requested_cap"] is True
    assert preview.json()["budget_delta"] == 100


def test_rest_high_value_order_requires_two_explicit_approvals(
    client: TestClient,
):
    user = create_user(client, "rest-high-value@example.com")
    token = user["access_token"]
    with fastapi_app.state.test_session.begin() as db:
        db.get(Dish, "D0001").price = 2_100
    assert add_item(client, token, "D0001").status_code == 200

    preview = client.post(
        "/api/orders/preview",
        headers=auth_header(token),
        json={},
    )
    confirmation_id = preview.json()["confirmation_id"]
    approval_endpoint = "/api/orders/confirm"
    placement = {
        "confirmation_id": confirmation_id,
        "confirmed": True,
    }

    high_first = client.post(
        approval_endpoint,
        headers=auth_header(token),
        json={**placement, "approval_type": "high_value"},
    )
    no_approvals = client.post(
        "/api/orders",
        headers=auth_header(token),
        json=placement,
    )
    standard = client.post(
        approval_endpoint,
        headers=auth_header(token),
        json={**placement, "approval_type": "standard"},
    )
    missing_second = client.post(
        "/api/orders",
        headers=auth_header(token),
        json=placement,
    )
    high_value = client.post(
        approval_endpoint,
        headers=auth_header(token),
        json={**placement, "approval_type": "high_value"},
    )
    placed = client.post(
        "/api/orders",
        headers=auth_header(token),
        json=placement,
    )

    assert preview.status_code == 200
    assert preview.json()["requires_high_value_approval"] is True
    assert high_first.status_code == 409
    assert no_approvals.status_code == 409
    assert standard.status_code == 200
    assert standard.json()["standard_confirmed"] is True
    assert standard.json()["high_value_confirmed"] is False
    assert missing_second.status_code == 409
    assert high_value.status_code == 200
    assert high_value.json()["high_value_confirmed"] is True
    assert placed.status_code == 201
    assert placed.json()["final_total"] == 2_100


def test_rest_order_placement_requires_a_preview_confirmation_id(
    client: TestClient,
):
    token = create_user(client, "confirmation-id-required@example.com")[
        "access_token"
    ]
    assert add_item(client, token, "D0001").status_code == 200

    rejected = client.post(
        "/api/orders",
        headers=auth_header(token),
        json={"confirmed": True},
    )
    cart = client.get("/api/cart", headers=auth_header(token)).json()
    with fastapi_app.state.test_session() as db:
        order_count = db.scalar(select(Order.id))

    assert rejected.status_code == 409
    assert rejected.json()["detail"]["code"] == "CONFIRMATION_REQUIRED"
    assert cart["items"][0]["dish_id"] == "D0001"
    assert order_count is None


def test_multi_restaurant_cart_has_one_combined_checkout_and_order(
    client: TestClient,
):
    token = create_user(client, "mixed@example.com")["access_token"]

    first = add_item(client, token, "D0001")
    second = add_item(client, token, "D0027")
    removed_primary = client.delete(
        "/api/cart/items/D0001",
        headers=auth_header(token),
    )
    restored_item = add_item(client, token, "D0001")
    cart = client.get("/api/cart", headers=auth_header(token))

    assert first.status_code == 200
    assert second.status_code == 200
    assert removed_primary.status_code == 200
    assert removed_primary.json()["restaurant_id"] == "R002"
    assert restored_item.status_code == 200
    assert len(cart.json()["restaurant_groups"]) == 2
    assert {group["restaurant_id"] for group in cart.json()["restaurant_groups"]} == {
        "R001",
        "R002",
    }
    assert sum(
        group["subtotal"] for group in cart.json()["restaurant_groups"]
    ) == cart.json()["subtotal"]

    preview = client.post(
        "/api/orders/preview",
        headers=auth_header(token),
        json={},
    )
    placed = place_order_with_confirmation(client, token)
    assert preview.status_code == 200
    assert len(preview.json()["restaurant_groups"]) == 2
    assert sum(
        group["subtotal"] for group in preview.json()["restaurant_groups"]
    ) == preview.json()["final_total"]
    assert placed.status_code == 201
    assert len(placed.json()["restaurant_groups"]) == 2
    assert {
        item["restaurant_id"] for item in placed.json()["items"]
    } == {"R001", "R002"}
    assert placed.json()["final_total"] == preview.json()["final_total"]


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
    ["quantity", "remove", "clear", "address", "diet"],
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
        now = datetime.now(UTC)
        confirmation = CheckoutConfirmation(
            confirmation_hash=hash_confirmation_id(
                f"confirmation-{operation}"
            ),
            user_id=user["user"]["id"],
            restaurant_id="R001",
            cart_snapshot={},
            snapshot_hash="a" * 64,
            delivery_address="123 Test Street",
            item_subtotal=0,
            delivery_fee=0,
            final_total=0,
            created_at=now,
            expires_at=now + timedelta(minutes=10),
        )
        db.add(confirmation)
        db.commit()
        confirmation_id = confirmation.id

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
    elif operation == "diet":
        response = client.put(
            "/api/auth/me",
            headers=headers,
            json={"diet": "jain"},
        )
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
        confirmation = db.get(CheckoutConfirmation, confirmation_id)
        assert confirmation is not None
        assert confirmation.invalidated_at is not None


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
    placed = place_order_with_confirmation(
        client,
        token,
        address="456 Preview Street",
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


def test_order_timestamps_are_utc_and_legacy_sqlite_values_remain_readable(
    client: TestClient,
    monkeypatch,
):
    fixed_placed_at = datetime(2026, 12, 26, 10, 0, tzinfo=UTC)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz:
                return fixed_placed_at.astimezone(tz)
            return fixed_placed_at.replace(tzinfo=None)

    monkeypatch.setattr(order_service, "datetime", FixedDateTime)
    token = create_user(client, "order-timestamp@example.com")["access_token"]
    headers = auth_header(token)
    assert add_item(client, token, "D0001").status_code == 200

    placed = place_order_with_confirmation(client, token)
    assert placed.status_code == 201
    assert placed.json()["created_at"] == "2026-12-26T10:00:00Z"
    assert placed.json()["updated_at"] == "2026-12-26T10:00:00Z"

    historical_placed_at = datetime(2024, 6, 1, 9, 30)
    historical_updated_at = datetime(2024, 6, 2, 10, 0)
    with fastapi_app.state.test_session() as db:
        order = db.get(Order, placed.json()["id"])
        assert order is not None
        order.created_at = historical_placed_at
        order.updated_at = historical_updated_at
        db.commit()
        stored_placed_at = order.created_at
        assert stored_placed_at.tzinfo is None

    detail = client.get(
        f"/api/orders/{placed.json()['id']}",
        headers=headers,
    )
    history = client.get("/api/orders", headers=headers)
    tracking = client.get(
        f"/api/orders/{placed.json()['id']}/track",
        headers=headers,
    )

    assert detail.json()["created_at"] == "2024-06-01T09:30:00Z"
    assert detail.json()["updated_at"] == "2024-06-02T10:00:00Z"
    assert history.json()["items"][0]["created_at"] == "2024-06-01T09:30:00Z"
    assert tracking.json()["updated_at"] == "2024-06-02T10:00:00Z"
    with fastapi_app.state.test_session() as db:
        persisted_order = db.get(Order, placed.json()["id"])
        assert persisted_order is not None
        assert persisted_order.created_at == stored_placed_at
        assert persisted_order.updated_at == historical_updated_at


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
    placed = place_order_with_confirmation(client, token)

    assert preview.status_code == 200
    assert preview.json()["item_subtotal"] == 400
    assert placed.status_code == 201
    assert placed.json()["item_subtotal"] == 400
    assert placed.json()["items"][0]["price"] == 400


def test_duplicate_order_submission_does_not_create_second_order(client: TestClient):
    token = create_user(client, "duplicate@example.com")["access_token"]
    headers = auth_header(token)
    assert add_item(client, token, "D0001").status_code == 200

    first = place_order_with_confirmation(client, token)
    second = place_order_with_confirmation(client, token)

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
                restaurant_id="R001",
                restaurant_name="Mango Leaf",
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
    placed = place_order_with_confirmation(client, token)
    order_id = placed.json()["id"]

    listed = client.get("/api/orders", headers=headers)
    detail = client.get(f"/api/orders/{order_id}", headers=headers)
    tracked = client.get(f"/api/orders/{order_id}/track", headers=headers)
    cancelled = client.post(f"/api/orders/{order_id}/cancel", headers=headers)

    assert placed.status_code == 201
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert tracked.status_code == 200
    assert tracked.json()["status"] == "PLACED"
    assert detail.json()["lifecycle"] == tracked.json()["lifecycle"]
    lifecycle = tracked.json()["lifecycle"]
    assert (
        lifecycle["current_status_description"]
        == "Your order is waiting for restaurant acceptance."
    )
    assert lifecycle["next_expected_stage"] == "ACCEPTED"
    assert lifecycle["is_delivered"] is False
    assert lifecycle["is_cancelled"] is False
    assert lifecycle["stages"][0]["occurred_at"].endswith("Z")
    assert lifecycle["stages"][0]["is_current"] is True
    assert lifecycle["stages"][1]["occurred_at"] is None
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"
    assert cancelled.json()["lifecycle"]["is_cancelled"] is True
    assert [
        stage["status"]
        for stage in cancelled.json()["lifecycle"]["completed_stages"]
    ] == ["PLACED"]


def test_failed_closed_restaurant_placement_does_not_clear_cart(client: TestClient):
    token = create_user(client, "closed@example.com")["access_token"]
    headers = auth_header(token)
    assert add_item(client, token, "D0001").status_code == 200
    assert add_item(client, token, "D0027").status_code == 200

    with fastapi_app.state.test_session() as db:
        restaurant = db.get(Restaurant, "R002")
        assert restaurant is not None
        restaurant.is_open = False
        db.commit()

    placed = place_order_with_confirmation(client, token)
    cart = client.get("/api/cart", headers=headers)

    assert placed.status_code == 409
    assert {item["dish_id"] for item in cart.json()["items"]} == {"D0001", "D0027"}


def test_valid_and_invalid_status_transitions(client: TestClient):
    token = create_user(client, "status@example.com")["access_token"]
    headers = auth_header(token)
    assert add_item(client, token, "D0001").status_code == 200
    order_id = place_order_with_confirmation(client, token).json()["id"]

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
        assert transitioned.lifecycle.stages[1].occurred_at is not None
        assert (
            transitioned.model_dump(mode="json")["lifecycle"]["stages"][1][
                "occurred_at"
            ].endswith("Z")
        )


def test_user_cannot_access_or_cancel_another_users_order(client: TestClient):
    first = create_user(client, "owner@example.com")
    second = create_user(client, "other@example.com")
    assert add_item(client, first["access_token"], "D0001").status_code == 200
    order_id = place_order_with_confirmation(
        client,
        first["access_token"],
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
    order_id = place_order_with_confirmation(client, token).json()["id"]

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
