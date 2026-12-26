from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.cart import Cart, CartItem
from app.models.dish import Dish
from app.models.user import User
from app.schemas.commerce import (
    CartItemRead,
    CartRead,
    CartRestaurantGroup,
    ClearCartResponse,
)
from app.services.checkout_invalidation import invalidate_agent_pending_checkouts
from app.services.confirmation_service import invalidate_user_confirmations
from app.services.dietary_rules import (
    dietary_restriction_message,
    load_current_dietary_profile,
    validate_cart_items_for_user,
    validate_dish_for_user,
)
from app.services.errors import CommerceError


def _cart_query():
    return select(Cart).options(
        joinedload(Cart.restaurant),
        selectinload(Cart.items).joinedload(CartItem.dish).joinedload(Dish.restaurant),
    )


def _cart_to_schema(cart: Cart, user: User) -> CartRead:
    grouped_items: dict[str, list[CartItemRead]] = {}
    restaurant_names: dict[str, str] = {}
    for item in sorted(
        cart.items,
        key=lambda item: (item.dish.restaurant_id, item.dish_id),
    ):
        restaurant = item.dish.restaurant
        dietary_issue = dietary_restriction_message(user, item.dish)
        cart_item = CartItemRead(
            dish_id=item.dish_id,
            restaurant_id=restaurant.id,
            restaurant_name=restaurant.name,
            name=item.dish.name,
            quantity=item.quantity,
            unit_price=item.dish.price,
            subtotal=item.dish.price * item.quantity,
            available=restaurant.is_open,
            dietary_allowed=dietary_issue is None,
            dietary_issue=dietary_issue,
        )
        grouped_items.setdefault(restaurant.id, []).append(cart_item)
        restaurant_names[restaurant.id] = restaurant.name

    restaurant_groups = [
        CartRestaurantGroup(
            restaurant_id=restaurant_id,
            restaurant_name=restaurant_names[restaurant_id],
            items=items,
            subtotal=sum(item.subtotal for item in items),
        )
        for restaurant_id, items in sorted(grouped_items.items())
    ]
    primary_group = next(
        (
            group
            for group in restaurant_groups
            if group.restaurant_id == cart.restaurant_id
        ),
        restaurant_groups[0] if restaurant_groups else None,
    )
    items = [
        item
        for group in restaurant_groups
        for item in group.items
    ]
    return CartRead(
        restaurant_id=primary_group.restaurant_id if primary_group else None,
        restaurant_name=primary_group.restaurant_name if primary_group else None,
        items=items,
        restaurant_groups=restaurant_groups,
        subtotal=sum(item.subtotal for item in items),
    )


def _commit(db: Session) -> None:
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise CommerceError(500, "Could not update cart") from exc


def _load_cart(db: Session, user_id: str) -> Cart | None:
    return db.scalar(_cart_query().where(Cart.user_id == user_id))


def _lock_cart(db: Session, user_id: str) -> Cart | None:
    return db.scalar(
        select(Cart)
        .where(Cart.user_id == user_id)
        .with_for_update()
    )


def _load_dish(db: Session, dish_id: str) -> Dish:
    dish = db.scalar(
        select(Dish)
        .options(joinedload(Dish.restaurant))
        .where(Dish.id == dish_id)
    )
    if dish is None:
        raise CommerceError(404, "Dish not found")
    if not dish.restaurant.is_open:
        raise CommerceError(409, "Dish is unavailable")
    return dish


def view_cart(db: Session, user_id: str) -> CartRead:
    user = load_current_dietary_profile(db, user_id)
    cart = _load_cart(db, user_id)
    if cart is None:
        return CartRead(
            restaurant_id=None,
            restaurant_name=None,
            items=[],
            subtotal=0,
        )
    return _cart_to_schema(cart, user)


def add_to_cart(
    db: Session,
    *,
    user_id: str,
    dish_id: str,
    quantity: int,
) -> CartRead:
    user = load_current_dietary_profile(db, user_id)
    dish = _load_dish(db, dish_id)
    validate_dish_for_user(user, dish)
    cart = _lock_cart(db, user_id)
    if cart is not None:
        existing_items = db.scalars(
            select(CartItem)
            .options(joinedload(CartItem.dish))
            .where(CartItem.cart_id == cart.id)
        ).all()
        validate_cart_items_for_user(user, existing_items)
    if cart is None:
        cart = Cart(user_id=user_id, restaurant_id=dish.restaurant_id)
        db.add(cart)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            cart = _lock_cart(db, user_id)
            if cart is None:
                raise CommerceError(500, "Could not create cart") from exc
    elif cart.restaurant_id is None:
        cart.restaurant_id = dish.restaurant_id
    item = db.scalar(
        select(CartItem).where(
            CartItem.cart_id == cart.id,
            CartItem.dish_id == dish_id,
        )
    )
    if item is None:
        db.add(CartItem(cart_id=cart.id, dish_id=dish_id, quantity=quantity))
    else:
        item.quantity += quantity
    invalidate_user_confirmations(db, user_id)
    invalidate_agent_pending_checkouts(db, user_id=user_id)
    _commit(db)

    updated = _load_cart(db, user_id)
    if updated is None:
        raise CommerceError(500, "Could not load updated cart")
    return _cart_to_schema(updated, user)


def update_cart_item(
    db: Session,
    *,
    user_id: str,
    dish_id: str,
    quantity: int,
) -> CartRead:
    cart = _lock_cart(db, user_id)
    if cart is None:
        raise CommerceError(404, "Cart item not found")

    item = db.scalar(
        select(CartItem)
        .options(joinedload(CartItem.dish).joinedload(Dish.restaurant))
        .where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id)
        .with_for_update()
    )
    if item is None:
        raise CommerceError(404, "Cart item not found")
    if not item.dish.restaurant.is_open:
        raise CommerceError(409, "Dish is unavailable")

    user = load_current_dietary_profile(db, user_id)
    cart_items = db.scalars(
        select(CartItem)
        .options(joinedload(CartItem.dish))
        .where(CartItem.cart_id == cart.id)
    ).all()
    validate_cart_items_for_user(user, cart_items)
    item.quantity = quantity
    invalidate_user_confirmations(db, user_id)
    invalidate_agent_pending_checkouts(db, user_id=user_id)
    _commit(db)
    updated = _load_cart(db, user_id)
    if updated is None:
        raise CommerceError(500, "Could not load updated cart")
    return _cart_to_schema(updated, user)


def remove_cart_item(
    db: Session,
    *,
    user_id: str,
    dish_id: str,
) -> CartRead:
    user = load_current_dietary_profile(db, user_id)
    cart = _lock_cart(db, user_id)
    if cart is None:
        raise CommerceError(404, "Cart item not found")

    item = db.scalar(
        select(CartItem)
        .where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id)
        .with_for_update()
    )
    if item is None:
        raise CommerceError(404, "Cart item not found")

    cart_id = item.cart_id
    db.delete(item)
    db.flush()
    remaining_restaurants = db.scalars(
        select(Dish.restaurant_id)
        .join(CartItem, CartItem.dish_id == Dish.id)
        .where(CartItem.cart_id == cart_id)
        .distinct()
        .order_by(Dish.restaurant_id)
    ).all()
    cart = db.get(Cart, cart_id)
    if cart is not None:
        if not remaining_restaurants:
            cart.restaurant_id = None
        elif cart.restaurant_id not in remaining_restaurants:
            cart.restaurant_id = remaining_restaurants[0]
    invalidate_user_confirmations(db, user_id)
    invalidate_agent_pending_checkouts(db, user_id=user_id)
    _commit(db)

    updated = _load_cart(db, user_id)
    if updated is None:
        raise CommerceError(500, "Could not load updated cart")
    return _cart_to_schema(updated, user)


def clear_cart(db: Session, *, user_id: str) -> ClearCartResponse:
    cart = _lock_cart(db, user_id)
    if cart is None:
        return ClearCartResponse()

    for item in db.scalars(select(CartItem).where(CartItem.cart_id == cart.id)).all():
        db.delete(item)
    cart.restaurant_id = None
    invalidate_user_confirmations(db, user_id)
    invalidate_agent_pending_checkouts(db, user_id=user_id)
    _commit(db)
    return ClearCartResponse()
