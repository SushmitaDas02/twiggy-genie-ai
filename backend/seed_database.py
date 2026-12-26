import argparse
import json
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import (
    Base,
    SessionLocal,
    engine,
    ensure_agent_schema,
    ensure_multi_restaurant_schema,
    ensure_sqlite_commerce_schema,
)
import app.models  # noqa: F401
from app.models.dish import Dish
from app.models.restaurant import Restaurant


def load_json(dataset_dir: Path, filename: str) -> list[dict]:
    with (dataset_dir / filename).open("r", encoding="utf-8") as source:
        return json.load(source)


def seed_database(dataset_dir: Path, reset: bool = False) -> tuple[int, int]:
    if not dataset_dir.exists():
        raise FileNotFoundError(f"Dataset directory not found: {dataset_dir}")

    ensure_sqlite_commerce_schema()
    ensure_agent_schema()
    Base.metadata.create_all(engine)
    ensure_multi_restaurant_schema(engine)
    restaurants = load_json(dataset_dir, "restaurants.json")
    dishes = load_json(dataset_dir, "dishes.json")

    with SessionLocal.begin() as session:
        if reset:
            session.query(Dish).delete()
            session.query(Restaurant).delete()

        if not reset and session.scalar(select(func.count()).select_from(Restaurant)):
            raise RuntimeError(
                "Database already contains restaurants. Use --reset to replace seed data."
            )

        for item in restaurants:
            session.add(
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
            )

        for item in dishes:
            session.add(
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
            )

    with SessionLocal() as session:
        restaurant_count = session.scalar(select(func.count()).select_from(Restaurant))
        dish_count = session.scalar(select(func.count()).select_from(Dish))
        return restaurant_count or 0, dish_count or 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed the Twiggy Genie database")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "dataset",
    )
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()

    restaurant_count, dish_count = seed_database(args.dataset, args.reset)
    print(
        f"Seeded {restaurant_count} restaurants and "
        f"{dish_count} dishes from {args.dataset}"
    )


if __name__ == "__main__":
    main()
