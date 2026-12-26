"""Deterministic constraint extraction and profile merge.

All safety-critical fields come from the authenticated user's server-side
profile (read-only GET /api/profile). Explicit user text can only *tighten*
dietary restrictions or add allergens/price/ETA limits, never relax them.
"""

from __future__ import annotations

import re
from typing import Any

DIET_RANK = {"jain": 4, "veg": 3, "eggetarian": 2, "nonveg": 1}

CITY_ALIASES = {
    "bangalore": "Bengaluru",
    "bengaluru": "Bengaluru",
    "mumbai": "Mumbai",
    "delhi": "Delhi",
    "new delhi": "Delhi",
    "hyderabad": "Hyderabad",
    "chennai": "Chennai",
    "madras": "Chennai",
    "pune": "Pune",
}

CUISINES = (
    "north indian",
    "south indian",
    "street food",
    "biryani",
    "chinese",
    "desserts",
    "healthy",
    "seafood",
)
CUISINE_SYNONYMS = {
    "dessert": "Desserts",
    "desserts": "Desserts",
    "chinese": "Chinese",
    "biryani": "Biryani",
    "north indian": "North Indian",
    "south indian": "South Indian",
    "street food": "Street Food",
    "healthy": "Healthy",
    "seafood": "Seafood",
}

ALLERGEN_PATTERNS: dict[str, str] = {
    "peanut": r"\b(?:no|without|avoid|exclude|allergic to|free(?: |-)from)\s+(?:peanuts?|groundnuts?)\b|\bpeanut[- ]free\b",
    "tree_nut": r"\b(?:no|without|avoid|exclude|allergic to|free(?: |-)from)\s+(?:tree nuts?|nuts?|cashews?|almonds?)\b|\b(?:nut|tree[- ]nut)[- ]free\b",
    "dairy": r"\b(?:no|without|avoid|exclude|allergic to|free(?: |-)from)\s+(?:dairy|milk|cheese|lactose|ghee|curd|yogurt|yoghurt)\b|\bdairy[- ]free\b|\blactose[- ]free\b",
    "gluten": r"\b(?:no|without|avoid|exclude|allergic to|free(?: |-)from)\s+gluten\b|\bgluten[- ]free\b",
    "soy": r"\b(?:no|without|avoid|exclude|allergic to|free(?: |-)from)\s+(?:soy|soya|soybean)\b|\bsoy[- ]free\b",
    "egg": r"\b(?:no|without|avoid|exclude|allergic to|free(?: |-)from)\s+eggs?\b|\begg[- ]free\b",
    "shellfish": r"\b(?:no|without|avoid|exclude|allergic to|free(?: |-)from)\s+(?:shellfish|prawns?|shrimp|crab)\b|\bshellfish[- ]free\b",
}

WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                "seven": 7, "eight": 8, "nine": 9, "ten": 10}

STOPWORDS = frozenset({
    "a", "an", "the", "i", "me", "my", "want", "would", "like", "order", "get",
    "please", "something", "anything", "nice", "good", "food", "dish", "dishes",
    "some", "for", "to", "of", "with", "without", "no", "and", "or", "that",
    "arrives", "arrive", "in", "under", "below", "within", "less", "than", "budget",
    "spicy", "mild", "vegetarian", "veg", "nonveg", "non", "jain", "eggetarian",
    "free", "allergic", "from", "at", "office", "lunch", "dinner", "breakfast",
    "meal", "light", "heavy", "make", "it", "recommend", "whatever",
    "they", "rs", "inr", "today", "now", "please", "am", "is", "are", "have",
    "peanut", "peanuts", "dairy", "gluten", "soy", "nuts",
    "tree", "shellfish", "minutes", "min", "mins", "delivery", "delivered",
})


def normalize_city(value: str | None) -> str | None:
    if not value:
        return None
    return CITY_ALIASES.get(str(value).strip().lower())


def normalize_diet(value: str | None) -> str | None:
    if not value:
        return None
    v = str(value).strip().lower().replace("-", "").replace(" ", "")
    if v in {"veg", "vegetarian"}:
        return "veg"
    if v == "jain":
        return "jain"
    if v in {"eggetarian", "eggiterian", "ovo", "ovovegetarian"}:
        return "eggetarian"
    if v in {"nonveg", "nonvegetarian"}:
        return "nonveg"
    return None


def combine_diets(profile_diet: str | None, text_diet: str | None) -> str | None:
    """Return the stricter diet; text may tighten but never relax the profile."""
    pd = normalize_diet(profile_diet)
    td = normalize_diet(text_diet)
    if pd is None:
        return td
    if td is None:
        return pd
    return pd if DIET_RANK.get(pd, 0) >= DIET_RANK.get(td, 0) else td


def extract_constraints(message: str, profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """Extract typed constraints from natural language and merge with profile."""
    profile = profile or {}
    text = str(message or "")
    low = text.lower()

    # Diet (explicit, ordered longest-first to avoid 'veg' matching inside 'nonveg').
    text_diet: str | None = None
    for pattern, diet in (
        (r"\bnon[\s-]?veg(?:etarian)?\b", "nonveg"),
        (r"\beggetarian\b|\bovo[\s-]?vegetarian\b", "eggetarian"),
        (r"\bjain\b", "jain"),
        (r"\bveg(?:etarian)?\b", "veg"),
    ):
        if re.search(pattern, low):
            text_diet = diet
            break
    diet = combine_diets(profile.get("diet"), text_diet)

    allergens: set[str] = {
        str(a).strip().lower().replace(" ", "_") for a in (profile.get("allergens") or [])
    }
    for code, pattern in ALLERGEN_PATTERNS.items():
        if re.search(pattern, low):
            allergens.add(code)

    city = normalize_city(profile.get("city"))
    city_match = re.search(
        r"\b(?:in|at|to|for)\s+(bangalore|bengaluru|mumbai|delhi|new delhi|hyderabad|chennai|madras|pune)\b",
        low,
    )
    if city_match:
        city = normalize_city(city_match.group(1)) or city

    budget: float | None = None
    budget_match = re.search(
        r"\b(?:under|below|less than|up to|max(?:imum)?|within|budget(?: of)?)\s*(?:rs\.?|inr|₹)?\s*(\d{2,5})\b",
        low,
    )
    if not budget_match:
        budget_match = re.search(r"(?:₹|rs\.?|inr)\s*(\d{2,5})\b", low)
    if budget_match:
        budget = float(budget_match.group(1))

    profile_budget = profile.get("default_budget_inr")
    if budget is None and profile_budget is not None:
        try:
            budget = float(profile_budget)
        except (TypeError, ValueError):
            budget = None
    max_price = budget

    max_eta: int | None = None
    eta_match = re.search(
        r"\b(?:arrives?|deliver(?:y|ed)?|within|in)\s+(?:in\s+)?(\d{1,3})\s*(?:min(?:utes?)?|mins)\b",
        low,
    )
    if eta_match:
        max_eta = int(eta_match.group(1))

    spice_level: int | None = None
    if re.search(r"\b(?:very|extra|super|really)\s+spicy\b", low):
        spice_level = 5
    elif re.search(r"\bspicy\b", low):
        spice_level = 4
    elif re.search(r"\b(?:mild|less spicy|not spicy|non[- ]spicy)\b", low):
        spice_level = 1

    cuisine: str | None = None
    for key, canonical in CUISINE_SYNONYMS.items():
        if re.search(rf"\b{re.escape(key)}\b", low):
            cuisine = canonical
            break
    if cuisine is None:
        for c in CUISINES:
            if c not in CUISINE_SYNONYMS and re.search(rf"\b{re.escape(c)}\b", low):
                cuisine = c.title()
                break

    restaurant_query: str | None = None
    rest_match = re.search(
        r"\b(?:from|at)\s+(?:the\s+)?([A-Z][A-Za-z0-9 &'\-]{2,40}?)"
        r"(?=\s*,|\s+whatever|\s+that|\s+for\b|\s+please|\s+with|\s+under|\.|$)",
        text,
    )
    if rest_match:
        restaurant_query = rest_match.group(1).strip()

    # Quantity patterns.
    quantity: int | None = None
    is_quantity_edit = False
    qty_edit = re.search(
        r"\b(?:make it|change (?:it|to)|set quantity(?: to)?|quantity)\s+(one|two|three|four|five|six|seven|eight|nine|ten|\d{1,2})\b",
        low,
    )
    if qty_edit:
        is_quantity_edit = True
        raw = qty_edit.group(1)
        quantity = WORD_NUMBERS.get(raw, int(raw) if raw.isdigit() else None)
    if quantity is None:
        for_two = re.search(r"\bfor\s+(one|two|three|four|five|six|seven|eight|nine|ten|\d{1,2})\b", low)
        if for_two:
            raw = for_two.group(1)
            quantity = WORD_NUMBERS.get(raw, int(raw) if raw.isdigit() else None)
    if quantity is None:
        order_qty = re.search(r"\border\s+(\d{1,2})\s+[a-zA-Z]", low)
        if order_qty:
            quantity = int(order_qty.group(1))
    if quantity is None:
        portion_qty = re.search(r"\b(\d{1,2})\s+(?:x\s+)?(?:portions?|plates?|orders?)\b", low)
        if portion_qty:
            quantity = int(portion_qty.group(1))

    # Intent classification for non-search operations.
    is_cart_view = bool(
        re.search(r"\b(?:view|show|see|what'?s in|check)\s+(?:my\s+)?cart\b", low)
        or low.strip() in {"cart", "my cart"}
    )
    order_action: str | None = None
    if re.search(r"\bcancel\b", low) and re.search(r"\border\b", low):
        order_action = "cancel"
    elif re.search(r"\b(?:track|status|where is|where'?s)\b", low) and re.search(
        r"\border\b", low
    ):
        order_action = "track"

    # Approximate dish tokens (untrusted text, used only for structured matching).
    cleaned = low
    cleaned = re.sub(r"\bfrom\s+[A-Za-z0-9 &'\-]+", " ", text, flags=0).lower()
    for pattern in ALLERGEN_PATTERNS.values():
        cleaned = re.sub(pattern, " ", cleaned)
    cleaned = re.sub(
        r"\b(?:under|below|less than|up to|max(?:imum)?|within|budget(?: of)?)\s*(?:rs\.?|inr|₹)?\s*\d{2,5}\b",
        " ",
        cleaned,
    )
    cleaned = re.sub(
        r"\b(?:arrives?|deliver(?:y|ed)?|within|in)\s+(?:in\s+)?\d{1,3}\s*(?:min(?:utes?)?|mins)\b",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"\b(?:for\s+(?:one|two|three|four|five|\d{1,2}))\b", " ", cleaned)
    cleaned = re.sub(r"\b(?:make it|change to|quantity)\s+(?:one|two|three|four|five|\d{1,2})\b", " ", cleaned)
    dish_tokens = [
        w.rstrip("s") if len(w) > 4 and w.endswith("s") else w
        for w in re.findall(r"[a-z]{3,}", cleaned)
        if w not in STOPWORDS
    ]

    explicit_budget = budget if budget_match else None
    is_vague = bool(
        not dish_tokens
        and not cuisine
        and not restaurant_query
        and explicit_budget is None
        and max_eta is None
        and spice_level is None
        and re.search(
            r"\b(?:something nice|something good|anything|surprise me|order food|something to eat|some food)\b",
            low,
        )
    )

    return {
        "diet": diet,
        "allergens": sorted(allergens),
        "city": city,
        "max_price": max_price,
        "explicit_budget": explicit_budget,
        "profile_budget": profile_budget,
        "max_eta": max_eta,
        "spice_level": spice_level,
        "cuisine": cuisine,
        "restaurant_query": restaurant_query,
        "dish_tokens": dish_tokens,
        "quantity": quantity,
        "is_quantity_edit": is_quantity_edit,
        "is_cart_view": is_cart_view,
        "order_action": order_action,
        "is_vague": is_vague,
        "message": text,
    }
