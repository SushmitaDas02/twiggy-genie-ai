const DIET_LABEL = {
  veg: "Vegetarian",
  eggetarian: "Eggetarian",
  jain: "Jain",
  nonveg: "Non-vegetarian",
};

const VALID_CLASSIFICATIONS = new Set(["veg", "egg", "nonveg"]);

export function getDietaryRestrictionMessage(dish, user) {
  const classification = typeof dish?.veg_type === "string"
    ? dish.veg_type.trim().toLowerCase()
    : "";
  if (!VALID_CLASSIFICATIONS.has(classification)) {
    return "Not available — dietary classification is unverified.";
  }
  if (!user) return null;

  const profileAllergens = new Set(
    (user.allergens || []).map((allergen) => allergen.trim().toLowerCase()),
  );
  const matchingAllergens = (dish.allergens || [])
    .map((allergen) => allergen.trim().toLowerCase())
    .filter((allergen) => profileAllergens.has(allergen));
  if (matchingAllergens.length) {
    return `Not available — contains allergen(s): ${[...new Set(matchingAllergens)].join(", ")}.`;
  }

  const allowed = {
    veg: new Set(["veg"]),
    eggetarian: new Set(["veg", "egg"]),
    jain: new Set(["veg"]),
    nonveg: VALID_CLASSIFICATIONS,
  }[user.diet];
  if (!allowed) {
    return "Not available — your profile diet preference is not recognized.";
  }
  if (
    allowed.has(classification)
    && (user.diet !== "jain" || dish.jain_friendly === true)
  ) {
    return null;
  }
  return `Not available — your profile is ${DIET_LABEL[user.diet]}.`;
}
