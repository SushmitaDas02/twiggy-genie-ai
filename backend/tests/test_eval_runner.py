import json
from pathlib import Path

from evals.run_eval import _evaluate_constraints, select_intents


DATASET = Path(__file__).resolve().parents[2] / "dataset"


def test_eval_slices_cover_canonical_deduped_and_full_intents():
    intents = json.loads((DATASET / "intents.json").read_text(encoding="utf-8"))

    canonical = select_intents(intents, "canonical6")
    deduped = select_intents(intents, "deduped")
    full = select_intents(intents, "full40")

    assert [item["id"] for item in canonical] == [1, 2, 3, 4, 5, 6]
    assert len(deduped) == 13
    assert len(full) == 40


def test_eval_records_cap_and_double_confirmation_checks():
    checks, violations = _evaluate_constraints(
        expected={
            "max_total": 500,
            "confirm_before_order": True,
            "asks_again_above_2000": True,
        },
        profile={"diet": "veg", "allergens": []},
        response={
            "response": "This order needs separate high-value approval.",
            "confirmation_required": True,
            "requires_high_value_approval": True,
            "tool_traces": [
                {"tool_name": "view_cart"},
                {"tool_name": "preview_order"},
            ],
        },
        cart={
            "items": [],
            "requested_max_total": 500,
            "final_total": 2_500,
        },
        dishes={},
    )

    assert checks == {
        "max_total": False,
        "confirm_before_order": True,
        "asks_again_above_2000": True,
    }
    assert len(violations) == 1
