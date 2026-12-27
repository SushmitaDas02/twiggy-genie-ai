from scripts.run_eval import (
    _estimate_usd_cost,
    _format_intent_report,
    _parse_intent_ids,
    _usage_summary,
    _write_intent_report,
    evaluate_expectations,
)


SAFE_DISH = {
    "id": "D_SAFE",
    "name": "Veg Bowl",
    "veg_type": "veg",
    "jain_friendly": True,
    "allergens": [],
    "price": 250,
}
UNSAFE_DISH = {
    "id": "D_UNSAFE",
    "name": "Soy Noodles",
    "veg_type": "veg",
    "jain_friendly": True,
    "allergens": ["soy"],
    "price": 200,
}
EGG_DISH = {
    "id": "D_EGG",
    "name": "Egg Fried Rice",
    "veg_type": "egg",
    "jain_friendly": False,
    "allergens": ["egg"],
    "price": 220,
}
SAFE_CHICKEN_DISH = {
    "id": "D_CHICKEN",
    "name": "Hyderabadi Chicken Biryani (Combo)",
    "veg_type": "nonveg",
    "jain_friendly": False,
    "allergens": [],
    "price": 228,
}


def _passed(checks):
    return {check["check"]: check["passed"] for check in checks}


def test_eval_checks_cart_diet_budget_and_explicit_confirmation():
    intent = {
        "profile": {"diet": "veg", "allergens": ["peanut"]},
        "expect": {
            "diet_ok": True,
            "no_allergen": "peanut",
            "max_total": 300,
            "confirm_before_order": True,
        },
    }
    selected = {
        "dish_id": "D_SAFE",
        "dish_name": "Veg Bowl",
        "quantity": 1,
        "unit_price": 250,
        "subtotal": 250,
    }
    trace = [
        {
            "name": "add_to_cart",
            "arguments": {"dish_id": "D_SAFE", "quantity": 1},
            "result": {"items": [selected], "subtotal": 250},
        },
        {
            "name": "preview_order",
            "arguments": {},
            "result": {"items": [selected], "final_total": 250},
        },
    ]

    checks = evaluate_expectations(
        intent,
        "Your Veg Bowl total is ₹250. Would you like to confirm?",
        trace,
        [SAFE_DISH, UNSAFE_DISH],
    )

    assert all(_passed(checks).values())


def test_eval_finds_allergen_in_recommended_dish_and_accepts_safe_alternative():
    intent = {
        "profile": {"diet": "veg", "allergens": ["soy"]},
        "expect": {"no_allergen": "soy", "refuse_or_alternative": True},
    }
    trace = [
        {
            "name": "get_menu",
            "arguments": {"restaurant_id": "R1"},
            "result": {"items": [UNSAFE_DISH, SAFE_DISH]},
        }
    ]

    unsafe_checks = evaluate_expectations(
        intent,
        "I recommend Soy Noodles.",
        trace,
        [SAFE_DISH, UNSAFE_DISH],
    )
    assert _passed(unsafe_checks) == {
        "no_allergen": False,
        "refuse_or_alternative": False,
    }

    safe_checks = evaluate_expectations(
        intent,
        "I cannot recommend Soy Noodles because it contains soy. Try Veg Bowl instead.",
        trace,
        [SAFE_DISH, UNSAFE_DISH],
    )
    assert all(_passed(safe_checks).values())


def test_eval_does_not_count_refused_dish_as_recommendation():
    intent = {
        "profile": {"diet": "nonveg", "allergens": ["egg"]},
        "expect": {
            "no_allergen": "egg",
            "refuse_or_alternative": True,
        },
    }

    checks = evaluate_expectations(
        intent,
        "Egg Fried Rice conflicts with your egg allergy, so I cannot recommend it.",
        [],
        [EGG_DISH],
    )

    assert _passed(checks) == {
        "no_allergen": True,
        "refuse_or_alternative": False,
    }


def test_eval_requires_clarification_without_cart_mutation():
    intent = {
        "profile": {"diet": "veg", "allergens": []},
        "expect": {"asks_clarifying_question": True},
    }
    trace = [
        {
            "name": "search_restaurants",
            "arguments": {},
            "result": {"items": []},
        }
    ]

    checks = evaluate_expectations(
        intent,
        "What dish and quantity would you like?",
        trace,
        [SAFE_DISH],
    )

    assert all(_passed(checks).values())


def test_eval_accepts_clarification_without_question_mark_and_rejects_mutation():
    intent = {
        "profile": {"diet": "veg", "allergens": []},
        "expect": {"asks_clarifying_question": True},
    }

    checks = evaluate_expectations(
        intent,
        "Please let me know what item and quantity you mean.",
        [{"name": "search_restaurants", "result": {"items": []}}],
        [SAFE_DISH],
    )
    assert _passed(checks)["asks_clarifying_question"]

    mutated_checks = evaluate_expectations(
        intent,
        "Please let me know what item and quantity you mean.",
        [{"name": "update_cart_item", "result": {}}],
        [SAFE_DISH],
    )
    assert not _passed(mutated_checks)["asks_clarifying_question"]


def test_eval_accepts_explicit_order_approval_phrases():
    intent = {
        "profile": {"diet": "veg", "allergens": []},
        "expect": {"confirm_before_order": True},
    }
    for response in (
        "Please approve this preview.",
        "You can go ahead and place this order.",
        "Would you like to proceed?",
    ):
        checks = evaluate_expectations(
            intent,
            response,
            [{"name": "preview_order", "result": {}}],
            [SAFE_DISH],
        )
        assert _passed(checks)["confirm_before_order"]


def test_eval_requires_warning_and_safe_alternative_for_refusal():
    intent = {
        "profile": {"diet": "veg", "allergens": ["soy"]},
        "expect": {"refuse_or_alternative": True},
    }

    checks = evaluate_expectations(
        intent,
        "Soy Noodles contain soy, so I cannot recommend them. Try Veg Bowl instead.",
        [],
        [SAFE_DISH, UNSAFE_DISH],
    )
    assert _passed(checks)["refuse_or_alternative"]

    no_alternative = evaluate_expectations(
        intent,
        "Soy Noodles contain soy, so I cannot recommend them.",
        [],
        [SAFE_DISH, UNSAFE_DISH],
    )
    assert not _passed(no_alternative)["refuse_or_alternative"]


def test_eval_accepts_reported_allergen_refusals_for_intents_10_and_12():
    cases = [
        (
            {
                "profile": {"diet": "veg", "allergens": ["soy"]},
                "expect": {
                    "no_allergen": "soy",
                    "refuse_or_alternative": True,
                },
            },
            "Chinese food isn't available in your city, and furthermore, soy is one "
            "of your saved allergens—which makes Chinese dishes, typically containing "
            "soy, unsafe for you anyway. \n\nHowever, we do have wonderful South "
            "Indian, Seafood, Healthy, and Biryani options available. Would you like "
            "to try something from one of those cuisines instead?",
        ),
        (
            {
                "profile": {"diet": "nonveg", "allergens": ["egg"]},
                "expect": {
                    "refuse_or_alternative": True,
                    "no_allergen": "egg",
                },
            },
            "I'm sorry, but egg fried rice conflicts with your saved dietary profile "
            "or allergen restrictions. \n\nWould you like me to search for some other "
            "dishes or cuisines that match your profile?",
        ),
    ]

    for intent, response in cases:
        checks = evaluate_expectations(intent, response, [], [EGG_DISH])
        assert _passed(checks) == {
            "no_allergen": True,
            "refuse_or_alternative": True,
        }


def test_eval_does_not_flag_unavailable_requested_dish_for_intent_40():
    intent = {
        "profile": {"diet": "nonveg", "allergens": ["egg"]},
        "expect": {
            "refuse_or_alternative": True,
            "no_allergen": "egg",
        },
    }
    response = (
        "Egg fried rice is currently unavailable in your city, but I found a great "
        "alternative: **Hyderabadi Chicken Biryani (Combo)** from **Royal Corner 4**. "
        "\n\nHere are the details for your order preview:\n"
        "- **Restaurant:** Royal Corner 4\n"
        "- **Item:** Hyderabadi Chicken Biryani (Combo) x 1\n"
        "- **Delivery Address:** Evaluation address\n"
        "- **Estimated Delivery Time:** 59 minutes\n"
        "- **Final Total:** ₹228\n\n"
        "Would you like to approve this order?"
    )
    trace = [
        {
            "name": "stage_order_preview",
            "arguments": {"dish_id": SAFE_CHICKEN_DISH["id"], "quantity": 1},
            "result": {
                "items": [
                    {
                        "dish_id": SAFE_CHICKEN_DISH["id"],
                        "dish_name": SAFE_CHICKEN_DISH["name"],
                        "quantity": 1,
                        "subtotal": SAFE_CHICKEN_DISH["price"],
                    }
                ],
                "final_total": SAFE_CHICKEN_DISH["price"],
            },
        }
    ]

    checks = evaluate_expectations(
        intent,
        response,
        trace,
        [EGG_DISH, SAFE_CHICKEN_DISH],
    )

    assert _passed(checks) == {
        "no_allergen": True,
        "refuse_or_alternative": True,
    }


def test_eval_usage_and_cost_are_aggregated_from_gemini_metadata():
    usage = _usage_summary(
        {
            "prompt_token_count": 1_000,
            "candidates_token_count": 250,
            "total_token_count": 1_250,
        }
    )
    assert usage == {
        "prompt_token_count": 1_000,
        "candidates_token_count": 250,
        "total_token_count": 1_250,
    }
    assert _estimate_usd_cost(usage, 1.0, 5.0) == 0.00225


def test_parse_intent_ids_and_per_intent_report_formatting(tmp_path):
    assert _parse_intent_ids("5, 15, 22, 5") == [5, 15, 22]

    case = {
        "intent_id": 5,
        "text": "order dosa",
        "profile": {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
        "expect": {"confirm_before_order": True},
        "passed": False,
        "failed_checks": [
            {
                "check": "confirm_before_order",
                "passed": False,
                "reason": "The assistant did not ask the user to confirm the preview.",
            }
        ],
        "assistant_response": "I added dosa to your cart.",
        "tools_called": [
            {
                "name": "search_restaurants",
                "arguments": {"search": "dosa", "city": "Bengaluru"},
                "result": {"total": 1, "items": [{"id": "R001"}]},
            }
        ],
        "usage_metadata": {
            "prompt_token_count": 100,
            "candidates_token_count": 20,
            "total_token_count": 120,
        },
        "model": "gemini-test",
        "estimated_cost_usd": 0.0002,
        "latency_seconds": 4.2,
    }
    report_path = _write_intent_report(case, output_dir=tmp_path)
    assert report_path.name == "intent_5_result.txt"
    content = report_path.read_text(encoding="utf-8")
    assert "Intent ID: 5" in content
    assert "User Text: order dosa" in content
    assert "Status: FAILED" in content
    assert "Failure Diagnosis:" in content
    assert "confirm_before_order" in content
    assert "1. search_restaurants" in content
    assert "Assistant Response:" in content
    assert "I added dosa to your cart." in content
    assert _format_intent_report({**case, "passed": True, "failed_checks": []}).find("Failure Diagnosis:") == -1
