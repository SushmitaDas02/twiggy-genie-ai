from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.models.dish import Dish
from app.models.restaurant import Restaurant
from app.schemas.commerce import (
    DishRead,
    DishListResponse,
    RestaurantListResponse,
    RestaurantRead,
)
from app.models.user import User
from app.services.dietary_rules import dietary_restriction_message
from app.services.errors import CommerceError


def _contains_pattern(value: str) -> str:
    escaped = value.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def restaurant_to_schema(restaurant: Restaurant) -> RestaurantRead:
    return RestaurantRead.model_validate(restaurant)


def dish_to_schema(dish: Dish, *, available: bool) -> DishRead:
    return DishRead(
        id=dish.id,
        restaurant_id=dish.restaurant_id,
        name=dish.name,
        veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        spice_level=dish.spice_level,
        allergens=dish.allergens,
        price=dish.price,
        prep_minutes=dish.prep_minutes,
        rating=dish.rating,
        description=None,
        available=available,
    )


def search_restaurants(
    db: Session,
    *,
    search: str | None,
    city: str | None,
    cuisine: str | None,
    min_rating: float | None,
    vegetarian: bool | None,
    price_min: int | None,
    price_max: int | None,
    page: int,
    page_size: int,
) -> RestaurantListResponse:
    query = select(Restaurant)
    count_query = select(func.count()).select_from(Restaurant)

    if search:
        pattern = f"%{search.strip()}%"
        query = query.where(Restaurant.name.ilike(pattern))
        count_query = count_query.where(Restaurant.name.ilike(pattern))
    if city and city.strip():
        pattern = _contains_pattern(city)
        query = query.where(Restaurant.city.ilike(pattern, escape="\\"))
        count_query = count_query.where(Restaurant.city.ilike(pattern, escape="\\"))
    if cuisine:
        query = query.where(Restaurant.cuisine.ilike(cuisine.strip()))
        count_query = count_query.where(Restaurant.cuisine.ilike(cuisine.strip()))
    if min_rating is not None:
        query = query.where(Restaurant.rating >= min_rating)
        count_query = count_query.where(Restaurant.rating >= min_rating)
    if price_min is not None:
        query = query.where(Restaurant.price_band >= price_min)
        count_query = count_query.where(Restaurant.price_band >= price_min)
    if price_max is not None:
        query = query.where(Restaurant.price_band <= price_max)
        count_query = count_query.where(Restaurant.price_band <= price_max)
    if vegetarian is not None:
        veg_exists = exists(
            select(Dish.id).where(
                Dish.restaurant_id == Restaurant.id,
                Dish.veg_type == "veg",
            )
        )
        query = query.where(veg_exists if vegetarian else ~veg_exists)
        count_query = count_query.where(veg_exists if vegetarian else ~veg_exists)

    total = db.scalar(count_query) or 0
    restaurants = db.scalars(
        query.order_by(Restaurant.name, Restaurant.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return RestaurantListResponse(
        items=[restaurant_to_schema(item) for item in restaurants],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_restaurant(db: Session, restaurant_id: str) -> RestaurantRead:
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise CommerceError(404, "Restaurant not found")
    return restaurant_to_schema(restaurant)


def get_restaurant_model(db: Session, restaurant_id: str) -> Restaurant:
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise CommerceError(404, "Restaurant not found")
    return restaurant


def list_dishes(
    db: Session,
    restaurant_id: str,
    *,
    category: str | None,
    veg_type: str | None,
) -> list[DishRead]:
    restaurant = get_restaurant_model(db, restaurant_id)
    query = select(Dish).where(Dish.restaurant_id == restaurant_id)
    if category:
        query = query.where(Dish.name.ilike(f"%{category.strip()}%"))
    if veg_type:
        query = query.where(Dish.veg_type == veg_type)

    dishes = db.scalars(query.order_by(Dish.name, Dish.id)).all()
    return [
        dish_to_schema(dish, available=restaurant.is_open)
        for dish in dishes
    ]


def list_dishes_page(
    db: Session,
    restaurant_id: str,
    *,
    category: str | None,
    veg_type: str | None,
    page: int,
    page_size: int,
    user: User | None = None,
) -> DishListResponse:
    restaurant = get_restaurant_model(db, restaurant_id)
    query = select(Dish).where(Dish.restaurant_id == restaurant_id)
    count_query = select(func.count()).select_from(Dish).where(
        Dish.restaurant_id == restaurant_id
    )
    if category:
        pattern = f"%{category.strip()}%"
        query = query.where(Dish.name.ilike(pattern))
        count_query = count_query.where(Dish.name.ilike(pattern))
    if veg_type:
        query = query.where(Dish.veg_type == veg_type)
        count_query = count_query.where(Dish.veg_type == veg_type)

    offset = (page - 1) * page_size
    if user is None:
        total = db.scalar(count_query) or 0
        dishes = db.scalars(
            query.order_by(Dish.name, Dish.id)
            .offset(offset)
            .limit(page_size)
        ).all()
    else:
        eligible_dishes = [
            dish
            for dish in db.scalars(query.order_by(Dish.name, Dish.id)).all()
            if dietary_restriction_message(user, dish) is None
        ]
        total = len(eligible_dishes)
        dishes = eligible_dishes[offset : offset + page_size]
    return DishListResponse(
        items=[
            dish_to_schema(dish, available=restaurant.is_open)
            for dish in dishes
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_dish(db: Session, restaurant_id: str, dish_id: str) -> DishRead:
    restaurant = get_restaurant_model(db, restaurant_id)
    dish = db.scalar(
        select(Dish).where(
            Dish.id == dish_id,
            Dish.restaurant_id == restaurant_id,
        )
    )
    if dish is None:
        raise CommerceError(404, "Dish not found for this restaurant")
    return dish_to_schema(dish, available=restaurant.is_open)
