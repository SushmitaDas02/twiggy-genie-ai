from __future__ import annotations

import math
from datetime import datetime, time
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.dish import Dish
from app.models.restaurant import Restaurant
from app.models.user import User
from app.services.profile_guardrails import dish_profile_conflicts

CITY_COORDINATES: dict[str, tuple[float, float]] = {
    "bengaluru": (12.9716, 77.5946),
    "mumbai": (19.0760, 72.8777),
    "delhi": (28.6139, 77.2090),
    "chennai": (13.0827, 80.2707),
    "hyderabad": (17.3850, 78.4867),
    "pune": (18.5204, 73.8567),
}
EARTH_RADIUS_KM = 6371.0088
TRAVEL_MINUTES_PER_KM = 3
DELIVERY_BASE_BUFFER_MINUTES = 10
STORE_TIMEZONE = ZoneInfo("Asia/Kolkata")


def city_coordinates(city: str) -> tuple[float, float] | None:
    return CITY_COORDINATES.get(city.strip().casefold())


def resolve_coordinates(
    city: str,
    lat: float | None = None,
    lng: float | None = None,
) -> tuple[float | None, float | None]:
    if (lat is None) != (lng is None):
        raise ValueError("Both latitude and longitude must be provided together")
    if lat is not None and lng is not None:
        if not -90 <= lat <= 90 or not -180 <= lng <= 180:
            raise ValueError("Latitude or longitude is out of range")
        return lat, lng
    return city_coordinates(city) or (None, None)


def haversine_km(
    start_lat: float,
    start_lng: float,
    end_lat: float,
    end_lng: float,
) -> float:
    start_lat_radians = math.radians(start_lat)
    end_lat_radians = math.radians(end_lat)
    delta_lat = math.radians(end_lat - start_lat)
    delta_lng = math.radians(end_lng - start_lng)
    arc = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(start_lat_radians)
        * math.cos(end_lat_radians)
        * math.sin(delta_lng / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(min(1.0, arc)))


def delivery_eta_minutes(
    dish: Dish,
    restaurant: Restaurant,
    origin: tuple[float, float] | None,
) -> int | None:
    if origin is None:
        return None
    distance = haversine_km(*origin, restaurant.lat, restaurant.lng)
    travel_minutes = math.ceil(
        distance * TRAVEL_MINUTES_PER_KM + DELIVERY_BASE_BUFFER_MINUTES
    )
    return dish.prep_minutes + travel_minutes


def _resolved_origin(
    restaurant: Restaurant,
    user: User | None,
    origin: tuple[float, float] | None = None,
) -> tuple[float, float] | None:
    if origin is not None:
        return origin
    if user is not None:
        same_city = user.city.strip().casefold() == restaurant.city.strip().casefold()
        if not same_city:
            return city_coordinates(restaurant.city)
        if user.lat is not None and user.lng is not None:
            return (user.lat, user.lng)
    return city_coordinates(restaurant.city)


def restaurant_eta_minutes(
    db: Session,
    restaurant: Restaurant,
    user: User | None,
    *,
    origin: tuple[float, float] | None = None,
) -> int | None:
    resolved_origin = _resolved_origin(restaurant, user, origin)
    dishes = db.scalars(
        select(Dish).where(
            Dish.restaurant_id == restaurant.id,
            Dish.is_available.is_(True),
        )
    )
    estimates = [
        eta
        for dish in dishes
        if user is None or not dish_profile_conflicts(dish, user)
        if (eta := delivery_eta_minutes(dish, restaurant, resolved_origin)) is not None
    ]
    return min(estimates) if estimates else None


def restaurant_eta_minutes_bulk(
    db: Session,
    restaurants: list[Restaurant],
    user: User | None,
) -> dict[str, int | None]:
    if not restaurants:
        return {}

    restaurant_ids = [restaurant.id for restaurant in restaurants]
    dishes = db.scalars(
        select(Dish).where(
            Dish.restaurant_id.in_(restaurant_ids),
            Dish.is_available.is_(True),
        )
    )
    dishes_by_restaurant: dict[str, list[Dish]] = {
        restaurant_id: []
        for restaurant_id in restaurant_ids
    }
    for dish in dishes:
        dishes_by_restaurant[dish.restaurant_id].append(dish)

    estimates_by_restaurant: dict[str, int | None] = {}
    for restaurant in restaurants:
        resolved_origin = _resolved_origin(restaurant, user)
        estimates = [
            eta
            for dish in dishes_by_restaurant[restaurant.id]
            if user is None or not dish_profile_conflicts(dish, user)
            if (
                eta := delivery_eta_minutes(
                    dish,
                    restaurant,
                    resolved_origin,
                )
            ) is not None
        ]
        estimates_by_restaurant[restaurant.id] = (
            min(estimates) if estimates else None
        )
    return estimates_by_restaurant


def dish_eta_minutes(
    dish: Dish,
    restaurant: Restaurant,
    user: User | None,
    *,
    origin: tuple[float, float] | None = None,
) -> int | None:
    resolved_origin = _resolved_origin(restaurant, user, origin)
    return delivery_eta_minutes(dish, restaurant, resolved_origin)


def _store_now(simulated_time: str | time | datetime | None = None) -> time:
    value = simulated_time
    if value is None:
        value = get_settings().store_simulated_time
    if isinstance(value, datetime):
        return value.astimezone(STORE_TIMEZONE).timetz().replace(tzinfo=None)
    if isinstance(value, time):
        return value.replace(tzinfo=None)
    if value.casefold() == "real":
        return datetime.now(STORE_TIMEZONE).timetz().replace(tzinfo=None)
    try:
        return time.fromisoformat(value)
    except ValueError as error:
        raise ValueError("Store time must be HH:MM or 'real'") from error


def restaurant_accepting_orders(
    restaurant: Restaurant,
    simulated_time: str | time | datetime | None = None,
) -> bool:
    if not restaurant.is_open:
        return False
    try:
        current = _store_now(simulated_time)
        opening, closing = (
            time.fromisoformat(part.strip())
            for part in restaurant.open_hours.split("-", maxsplit=1)
        )
    except (ValueError, TypeError) as error:
        raise HTTPException(
            status_code=409,
            detail="Restaurant opening hours are invalid; orders cannot be accepted",
        ) from error

    if opening <= closing:
        return opening <= current < closing
    return current >= opening or current < closing


def require_restaurant_accepting_orders(
    restaurant: Restaurant,
    simulated_time: str | time | datetime | None = None,
) -> None:
    if not restaurant_accepting_orders(restaurant, simulated_time):
        raise HTTPException(
            status_code=409,
            detail="Restaurant is closed and cannot accept orders",
        )
