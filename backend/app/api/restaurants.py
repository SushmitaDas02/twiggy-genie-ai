from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.errors import raise_commerce_error
from app.database import get_db
from app.schemas.commerce import DishRead, RestaurantListResponse, RestaurantRead
from app.services.errors import CommerceError
from app.services.restaurant_service import (
    get_dish,
    get_restaurant,
    list_dishes,
    search_restaurants,
)


router = APIRouter(prefix="/api/restaurants", tags=["restaurants"])


@router.get("", response_model=RestaurantListResponse)
def list_restaurants(
    search: str | None = Query(default=None, max_length=100),
    city: str | None = Query(default=None, max_length=100),
    cuisine: str | None = Query(default=None, max_length=100),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    vegetarian: bool | None = None,
    price_min: int | None = Query(default=None, ge=1, le=4),
    price_max: int | None = Query(default=None, ge=1, le=4),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> RestaurantListResponse:
    if price_min is not None and price_max is not None and price_min > price_max:
        raise HTTPException(
            status_code=422,
            detail="price_min cannot exceed price_max",
        )
    return search_restaurants(
        db,
        search=search,
        city=city,
        cuisine=cuisine,
        min_rating=min_rating,
        vegetarian=vegetarian,
        price_min=price_min,
        price_max=price_max,
        page=page,
        page_size=page_size,
    )


@router.get("/{restaurant_id}", response_model=RestaurantRead)
def read_restaurant(
    restaurant_id: str,
    db: Session = Depends(get_db),
) -> RestaurantRead:
    try:
        return get_restaurant(db, restaurant_id)
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None


@router.get("/{restaurant_id}/menu", response_model=list[DishRead])
def read_menu(
    restaurant_id: str,
    category: str | None = Query(default=None, max_length=100),
    veg_type: Literal["veg", "egg", "nonveg"] | None = None,
    db: Session = Depends(get_db),
) -> list[DishRead]:
    try:
        return list_dishes(
            db,
            restaurant_id,
            category=category,
            veg_type=veg_type,
        )
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None


@router.get("/{restaurant_id}/menu/{dish_id}", response_model=DishRead)
def read_dish(
    restaurant_id: str,
    dish_id: str,
    db: Session = Depends(get_db),
) -> DishRead:
    try:
        return get_dish(db, restaurant_id, dish_id)
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None
