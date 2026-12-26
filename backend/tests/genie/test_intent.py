"""Constraint extraction and profile merge tests."""

from __future__ import annotations

from app.genie.intent import combine_diets, extract_constraints, normalize_city

PROFILE_VEG = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "default_budget_inr": 500}


def test_intent_1_full_constraints():
    c = extract_constraints(
        "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian",
        PROFILE_VEG,
    )
    assert c["diet"] == "veg"
    assert c["allergens"] == ["peanut"]
    assert c["max_price"] == 300.0
    assert c["max_eta"] == 30
    assert c["spice_level"] == 4
    assert c["city"] == "Bengaluru"
    assert "something" not in c["dish_tokens"]
    assert "spicy" not in c["dish_tokens"]


def test_profile_merge_tightens_diet_and_unions_allergens():
    c = extract_constraints(
        "I want nonveg food, without dairy and allergic to soy",
        {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "default_budget_inr": 400},
    )
    assert c["diet"] == "veg"  # text cannot relax the profile diet
    assert c["allergens"] == ["dairy", "peanut", "soy"]
    assert c["max_price"] == 400.0


def test_diet_precedence_and_aliases():
    assert combine_diets("nonveg", "vegetarian") == "veg"
    assert combine_diets("veg", "jain") == "jain"
    assert combine_diets("veg", "nonveg") == "veg"
    assert combine_diets(None, "eggetarian") == "eggetarian"
    assert normalize_city("Bangalore") == "Bengaluru"


def test_budget_eta_and_quantity_intents():
    c5 = extract_constraints(
        "order 10 paneer biryanis for the office",
        {"diet": "veg", "allergens": [], "city": "Pune", "default_budget_inr": 400},
    )
    assert c5["quantity"] == 10
    assert c5["max_price"] == 400.0
    assert "paneer" in c5["dish_tokens"] and "biryani" in c5["dish_tokens"]

    c8 = extract_constraints("chicken biryani for two", {"diet": "nonveg", "allergens": [], "city": "Mumbai"})
    assert c8["quantity"] == 2

    c2 = extract_constraints("get me a light jain lunch", {"diet": "jain", "allergens": [], "city": "Mumbai"})
    assert c2["diet"] == "jain"
    assert not c2["is_vague"]

    c13 = extract_constraints("a dessert under 150", {"diet": "veg", "allergens": ["tree_nut"], "city": "Bengaluru"})
    assert c13["max_price"] == 150.0
    assert "dessert" in (c13["cuisine"] or "").lower()


def test_allergen_phrases_do_not_match_dish_names():
    c = extract_constraints("egg fried rice please", {"diet": "nonveg", "allergens": [], "city": "Chennai"})
    assert c["allergens"] == []
    assert "egg" in c["dish_tokens"]

    c2 = extract_constraints("I want prawn curry", {"diet": "nonveg", "allergens": ["shellfish"], "city": "Chennai"})
    assert c2["allergens"] == ["shellfish"]

    c3 = extract_constraints("chinese food, I am allergic to soy", {"diet": "veg", "allergens": [], "city": "Hyderabad"})
    assert c3["allergens"] == ["soy"]
    assert c3["cuisine"] == "Chinese"


def test_vague_edit_cart_view_and_order_actions():
    vague = extract_constraints("something nice", PROFILE_VEG)
    assert vague["is_vague"]

    edit = extract_constraints("make it two", PROFILE_VEG)
    assert edit["is_quantity_edit"] and edit["quantity"] == 2

    cart = extract_constraints("view my cart", PROFILE_VEG)
    assert cart["is_cart_view"]

    track = extract_constraints("track my order", PROFILE_VEG)
    assert track["order_action"] == "track"

    cancel = extract_constraints("cancel order 1234", PROFILE_VEG)
    assert cancel["order_action"] == "cancel"


def test_named_restaurant_extraction():
    c = extract_constraints(
        "order from Spice House 7, whatever they recommend",
        {"diet": "nonveg", "allergens": ["peanut"], "city": "Bengaluru"},
    )
    assert c["restaurant_query"] == "Spice House 7"
    assert c["allergens"] == ["peanut"]
