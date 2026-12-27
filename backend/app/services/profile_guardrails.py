from app.models.dish import Dish
from app.models.user import User


def dish_profile_conflicts(dish: Dish, user: User) -> list[dict[str, str]]:
    conflicts: list[dict[str, str]] = []
    diet = user.diet.casefold()
    diet_conflict = (
        (diet == "veg" and dish.veg_type.casefold() != "veg")
        or (diet == "jain" and not dish.jain_friendly)
        or (diet == "eggetarian" and dish.veg_type.casefold() == "nonveg")
    )
    if diet_conflict:
        conflicts.append(
            {
                "code": "DIET_CONFLICT",
                "message": (
                    f"DIET_CONFLICT: {dish.name} is not compatible with your "
                    f"saved {user.diet} diet"
                ),
            }
        )

    profile_allergens = {
        allergen.strip().casefold()
        for allergen in (user.allergens or [])
        if allergen.strip()
    }
    matched_allergens = sorted(
        {
            allergen.strip().casefold()
            for allergen in (dish.allergens or [])
            if allergen.strip().casefold() in profile_allergens
        }
    )
    if matched_allergens:
        conflicts.append(
            {
                "code": "ALLERGEN_CONFLICT",
                "message": (
                    f"ALLERGEN_CONFLICT: {dish.name} contains "
                    f"{', '.join(matched_allergens)}, which conflicts with your "
                    "profile allergens"
                ),
            }
        )
    return conflicts
