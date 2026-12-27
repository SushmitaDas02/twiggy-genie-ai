from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.errors import raise_commerce_error
from app.core.security import get_current_user
from app.database import get_db
from app.models.user import User
from app.schemas.commerce import (
    CartItemAdd,
    CartItemUpdate,
    CartRead,
    ClearCartResponse,
)
from app.services.cart_service import (
    add_to_cart,
    clear_cart,
    remove_cart_item,
    update_cart_item,
    view_cart,
)
from app.services.errors import CommerceError


router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get("", response_model=CartRead)
def read_cart(
    max_total: int | None = Query(default=None, ge=0, le=1_000_000),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CartRead:
    try:
        return view_cart(db, user.id, requested_max_total=max_total)
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None


@router.post("/items", response_model=CartRead)
def add_item(
    payload: CartItemAdd,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CartRead:
    try:
        return add_to_cart(
            db,
            user_id=user.id,
            dish_id=payload.dish_id,
            quantity=payload.quantity,
            requested_max_total=payload.max_total,
        )
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None


@router.patch("/items/{dish_id}", response_model=CartRead)
def update_item(
    dish_id: str,
    payload: CartItemUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CartRead:
    try:
        return update_cart_item(
            db,
            user_id=user.id,
            dish_id=dish_id,
            quantity=payload.quantity,
            requested_max_total=payload.max_total,
        )
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None


@router.delete("/items/{dish_id}", response_model=CartRead)
def delete_item(
    dish_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> CartRead:
    try:
        return remove_cart_item(db, user_id=user.id, dish_id=dish_id)
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None


@router.delete("", response_model=ClearCartResponse)
def clear(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ClearCartResponse:
    try:
        return clear_cart(db, user_id=user.id)
    except CommerceError as exc:
        raise raise_commerce_error(exc) from None
