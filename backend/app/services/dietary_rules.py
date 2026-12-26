import re
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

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
        return (
            "This dish cannot be added because it contains an allergen in "
            f"your profile: {names}."
        )

    classification = (
        dish.veg_type.strip().casefold()
        if isinstance(dish.veg_type, str)
        else ""
    )
    if classification not in VALID_CLASSIFICATIONS:
        return (
            "This dish cannot be added because its dietary classification is "
            "missing or unverified. Please choose a dish with a verified "
            "dietary classification."
        )

    diet = user.diet.strip().casefold() if isinstance(user.diet, str) else ""
    diet_label = DIET_LABELS.get(diet)
    if diet_label is None:
        return "This dish cannot be added because your profile diet preference is invalid."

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
    else:
        dish_label = CLASSIFICATION_LABELS[classification]
        reason = f"This dish is classified as {dish_label}."
    return (
        f"This dish cannot be added because your profile diet preference is "
        f"{diet_label}. {reason} Update your diet preference in Profile if "
        "you want to order it."
    )


def validate_dish_for_user(user: User, dish: Dish) -> None:
    message = dietary_restriction_message(user, dish)
    if message is not None:
        raise CommerceError(409, message)


def validate_cart_items_for_user(
    user: User,
    items: Iterable[CartItem],
) -> None:
    for item in items:
        if item.dish is None:
            raise CommerceError(
                409,
                "A cart item is missing its verified dish classification.",
            )
        validate_dish_for_user(user, item.dish)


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
