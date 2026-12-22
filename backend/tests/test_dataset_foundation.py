import json
from pathlib import Path

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.database import Base
import app.models  # noqa: F401
from app.models.dish import Dish
from app.models.restaurant import Restaurant


DATASET_DIR = Path(__file__).resolve().parents[2] / "dataset"


def test_official_dataset_counts_and_fields():
    restaurants = json.loads(
        (DATASET_DIR / "restaurants.json").read_text(encoding="utf-8")
    )
    dishes = json.loads((DATASET_DIR / "dishes.json").read_text(encoding="utf-8"))
    intents = json.loads((DATASET_DIR / "intents.json").read_text(encoding="utf-8"))

    assert len(restaurants) == 120
    assert len(dishes) == 3000
    assert len(intents) == 40
    assert set(restaurants[0]) == {
        "id",
        "name",
        "city",
        "cuisine",
        "description",
        "lat",
        "lng",
        "rating",
        "open_hours",
        "is_open",
        "price_band",
    }
    assert set(dishes[0]) == {
        "id",
        "restaurant_id",
        "name",
        "veg_type",
        "jain_friendly",
        "spice_level",
        "allergens",
        "price",
        "prep_minutes",
        "rating",
    }


def test_models_persist_dataset(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'foundation.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    restaurants = json.loads(
        (DATASET_DIR / "restaurants.json").read_text(encoding="utf-8")
    )
    dishes = json.loads((DATASET_DIR / "dishes.json").read_text(encoding="utf-8"))

    with Session.begin() as session:
        session.add_all(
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
        session.flush()
        session.add_all(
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

    with Session() as session:
        assert session.scalar(select(func.count()).select_from(Restaurant)) == 120
        assert session.scalar(select(func.count()).select_from(Dish)) == 3000
        assert session.scalar(
            select(func.count()).select_from(Dish).where(Dish.restaurant_id == "R001")
        ) == 25
