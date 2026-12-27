import re
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models.cart import CartItem
from app.models.dish import Dish
from app.models.user import User
from app.services.errors import CommerceError

CLASSIFICATION_LABELS = {
    "veg": "Vegetarian",
    "egg": "Egg-containing",
    "nonveg": "Non-Vegetarian",
}
DIET_LABELS = {
    "veg": "Vegetarian",
    "eggetarian": "Eggetarian",
    "jain": "Jain",
    "nonveg": "Non-Vegetarian",
}
VALID_CLASSIFICATIONS = frozenset(CLASSIFICATION_LABELS)


def load_current_dietary_profile(db: Session, user_id: str) -> User:
    user = db.scalar(
        select(User)
        .where(User.id == user_id, User.is_active.is_(True))
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise CommerceError(401, "Authentication required")
    return user


def dietary_restriction_message(user: User, dish: Dish) -> str | None:
    rejection = dietary_rejection_details(user, dish)
    return rejection["message"] if rejection is not None else None


def dietary_rejection_details(
    user: User,
    dish: Dish,
) -> dict[str, object] | None:
    user_allergens = {
        allergen.strip().casefold()
        for allergen in user.allergens or []
        if isinstance(allergen, str) and allergen.strip()
    }
    matching_allergens = sorted(
        {
            allergen.strip()
            for allergen in dish.allergens or []
            if isinstance(allergen, str)
            and allergen.strip().casefold() in user_allergens
        },
        key=str.casefold,
    )
    if matching_allergens:
        names = ", ".join(matching_allergens)
        return {
            "code": "ALLERGEN_CONFLICT",
            "message": (
                "This dish cannot be added because it contains an allergen in "
                f"your profile: {names}."
            ),
            "dish_id": dish.id,
            "diet": user.diet,
            "classification": dish.veg_type,
            "allergens": matching_allergens,
        }

    classification = (
        dish.veg_type.strip().casefold()
        if isinstance(dish.veg_type, str)
        else ""
    )
    if classification not in VALID_CLASSIFICATIONS:
        return {
            "code": "UNVERIFIED_DIETARY_CLASSIFICATION",
            "message": (
                "This dish cannot be added because its dietary classification "
                "is missing or unverified. Please choose a dish with a "
                "verified dietary classification."
            ),
            "dish_id": dish.id,
            "diet": user.diet,
            "classification": None,
            "allergens": [],
        }

    diet = user.diet.strip().casefold() if isinstance(user.diet, str) else ""
    diet_label = DIET_LABELS.get(diet)
    if diet_label is None:
        return {
            "code": "INVALID_DIET_PROFILE",
            "message": (
                "This dish cannot be added because your profile diet "
                "preference is invalid."
            ),
            "dish_id": dish.id,
            "diet": diet,
            "classification": classification,
            "allergens": [],
        }

    allowed_classifications = {
        "veg": {"veg"},
        "eggetarian": {"veg", "egg"},
        "jain": {"veg"},
        "nonveg": VALID_CLASSIFICATIONS,
    }[diet]
    classification_allowed = classification in allowed_classifications
    jain_compatible = diet != "jain" or dish.jain_friendly
    if classification_allowed and jain_compatible:
        return None

    if diet == "jain":
        reason = "This dish is not verified as Jain-compatible."
        code = "JAIN_COMPATIBILITY_CONFLICT"
    else:
        dish_label = CLASSIFICATION_LABELS[classification]
        reason = f"This dish is classified as {dish_label}."
        code = "DIET_CONFLICT"
    return {
        "code": code,
        "message": (
            f"This dish cannot be added because your profile diet preference is "
            f"{diet_label}. {reason} Update your diet preference in Profile if "
            "you want to order it."
        ),
        "dish_id": dish.id,
        "diet": diet,
        "classification": classification,
        "allergens": [],
    }


def safe_dish_alternatives(
    db: Session,
    *,
    user: User,
    rejected_dish: Dish,
    requested_max_total: int | None = None,
    current_subtotal: int = 0,
    limit: int = 3,
) -> list[dict[str, object]]:
    budget_limit = (
        requested_max_total
        if requested_max_total is not None
        else user.default_budget
    )
    remaining = max(0, budget_limit - current_subtotal)
    if limit <= 0 or remaining <= 0:
        return []

    restaurant_city = rejected_dish.restaurant.city
    queries = [
        select(Dish)
        .options(joinedload(Dish.restaurant))
        .where(
            Dish.restaurant_id == rejected_dish.restaurant_id,
            Dish.id != rejected_dish.id,
            Dish.price <= remaining,
            Dish.restaurant.has(is_open=True),
        )
        .order_by(Dish.price, Dish.rating.desc(), Dish.id)
    ]
    queries.append(
        select(Dish)
        .join(Dish.restaurant)
        .options(joinedload(Dish.restaurant))
        .where(
            Dish.restaurant_id != rejected_dish.restaurant_id,
            Dish.id != rejected_dish.id,
            Dish.price <= remaining,
            Dish.restaurant.has(city=restaurant_city, is_open=True),
        )
        .order_by(Dish.price, Dish.rating.desc(), Dish.id)
    )

    alternatives: list[dict[str, object]] = []
    seen: set[str] = set()
    for query in queries:
        for dish in db.scalars(query):
            if dish.id in seen or dietary_restriction_message(user, dish) is not None:
                continue
            seen.add(dish.id)
            alternatives.append(
                {
                    "dish_id": dish.id,
                    "restaurant_id": dish.restaurant_id,
                    "restaurant_name": dish.restaurant.name,
                    "name": dish.name,
                    "veg_type": dish.veg_type,
                    "jain_friendly": dish.jain_friendly,
                    "allergens": list(dish.allergens or []),
                    "price": dish.price,
                    "in_profile_budget": (
                        current_subtotal + dish.price <= user.default_budget
                    ),
                    "within_requested_cap": (
                        requested_max_total is None
                        or current_subtotal + dish.price <= requested_max_total
                    ),
                }
            )
            if len(alternatives) == limit:
                return alternatives
    return alternatives


def validate_dish_for_user(
    user: User,
    dish: Dish,
    *,
    db: Session | None = None,
    requested_max_total: int | None = None,
    current_subtotal: int = 0,
) -> None:
    rejection = dietary_rejection_details(user, dish)
    if rejection is None:
        return
    if db is not None:
        rejection["alternatives"] = safe_dish_alternatives(
            db,
            user=user,
            rejected_dish=dish,
            requested_max_total=requested_max_total,
            current_subtotal=current_subtotal,
        )
    raise CommerceError(
        409,
        str(rejection["message"]),
        code=str(rejection["code"]),
        metadata={"rejection": rejection},
    )


def validate_cart_items_for_user(
    user: User,
    items: Iterable[CartItem],
    *,
    db: Session | None = None,
    requested_max_total: int | None = None,
) -> None:
    cart_items = list(items)
    subtotal = sum(
        item.quantity * item.dish.price
        for item in cart_items
        if item.dish is not None
    )
    for item in cart_items:
        if item.dish is None:
            raise CommerceError(
                409,
                "A cart item is missing its verified dish classification.",
                code="UNVERIFIED_DIETARY_CLASSIFICATION",
                metadata={
                    "rejection": {
                        "code": "UNVERIFIED_DIETARY_CLASSIFICATION",
                        "message": (
                            "A cart item is missing its verified dish "
                            "classification."
                        ),
                        "dish_id": item.dish_id,
                        "diet": user.diet,
                        "classification": None,
                        "allergens": [],
                        "alternatives": [],
                    }
                },
            )
        validate_dish_for_user(
            user,
            item.dish,
            db=db,
            requested_max_total=requested_max_total,
            current_subtotal=subtotal - item.quantity * item.dish.price,
        )


def safe_dietary_rejection(message: str) -> str | None:
    patterns = (
        r"This dish cannot be added because your profile diet preference is "
        r"(?:Vegetarian|Eggetarian|Jain|Non-Vegetarian)\. This dish is "
        r"classified as (?:Vegetarian|Egg-containing|Non-Vegetarian)\. "
        r"Update your diet preference in Profile if you want to order it\.",
        r"This dish cannot be added because your profile diet preference is "
        r"Jain\. This dish is not verified as Jain-compatible\. Update your "
        r"diet preference in Profile if you want to order it\.",
        r"This dish cannot be added because its dietary classification is "
        r"missing or unverified\. Please choose a dish with a verified "
        r"dietary classification\.",
        r"This dish cannot be added because it contains an allergen in your "
        r"profile: [\w ,_'-]{1,256}\.",
    )
    for pattern in patterns:
        match = re.search(pattern, message, flags=re.IGNORECASE)
        if match is not None:
            return match.group(0)
    return None


def is_safe_dietary_rejection(message: str) -> bool:
    return safe_dietary_rejection(message) is not None
