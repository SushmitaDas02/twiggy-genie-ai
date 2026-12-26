import { describe, expect, it } from "vitest";

import { getDietaryRestrictionMessage } from "./dietary";

const vegetarian = { diet: "veg", allergens: [] };

describe("dietary restriction display", () => {
  it("allows a dataset-classified vegetarian dish for a vegetarian profile", () => {
    expect(
      getDietaryRestrictionMessage(
        { veg_type: "veg", allergens: [], jain_friendly: false },
        vegetarian,
      ),
    ).toBeNull();
  });

  it.each(["egg", "nonveg"])(
    "marks %s dishes unavailable for a vegetarian profile",
    (vegType) => {
      expect(
        getDietaryRestrictionMessage(
          { veg_type: vegType, allergens: [], jain_friendly: false },
          vegetarian,
        ),
      ).toBe("Not available — your profile is Vegetarian.");
    },
  );

  it("applies allergen and Jain restrictions and blocks unknown classifications", () => {
    expect(
      getDietaryRestrictionMessage(
        { veg_type: "egg", allergens: ["Egg"], jain_friendly: false },
        { diet: "eggetarian", allergens: ["egg"] },
      ),
    ).toBe("Not available — contains allergen(s): egg.");
    expect(
      getDietaryRestrictionMessage(
        { veg_type: "veg", allergens: [], jain_friendly: false },
        { diet: "jain", allergens: [] },
      ),
    ).toBe("Not available — your profile is Jain.");
    expect(
      getDietaryRestrictionMessage(
        { veg_type: "unknown", allergens: [] },
        vegetarian,
      ),
    ).toBe("Not available — dietary classification is unverified.");
  });
});
