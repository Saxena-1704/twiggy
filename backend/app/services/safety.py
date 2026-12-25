"""Server-side diet, allergen, and structured-safety validation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from app.models.enums import Diet, VegType


@dataclass(frozen=True)
class SafetyResult:
    allowed: bool
    violations: tuple[str, ...]

    @property
    def is_safe(self) -> bool:
        return self.allowed


def diet_allows(diet: str | Diet, veg_type: str | VegType, jain_friendly: bool) -> bool:
    d = str(diet)
    v = str(veg_type)
    if d == Diet.VEG:
        return v == VegType.VEG
    if d == Diet.JAIN:
        return v == VegType.VEG and bool(jain_friendly)
    if d == Diet.EGGETARIAN:
        return v in {VegType.VEG, VegType.EGG}
    if d == Diet.NONVEG:
        return True
    # Fail safely on unknown diet.
    return False


def check_dish_safety(
    *,
    user_diet: str | Diet,
    user_allergens: Iterable[str],
    veg_type: str | VegType,
    jain_friendly: bool,
    dish_allergens: Iterable[str],
    allergens_complete: bool,
) -> SafetyResult:
    """Validate a dish against structured attributes only.

    Missing/unknown allergen information is treated conservatively whenever the
    user has any allergen: it is never presented as verified safe.
    """
    violations: list[str] = []
    if not diet_allows(user_diet, veg_type, jain_friendly):
        violations.append("diet_conflict")

    user_allergen_set = {str(a).strip().lower() for a in user_allergens if str(a).strip()}
    dish_allergen_set = {str(a).strip().lower() for a in dish_allergens if str(a).strip()}

    if user_allergen_set:
        if not allergens_complete:
            violations.append("unknown_allergen_info")
        else:
            overlap = sorted(user_allergen_set & dish_allergen_set)
            if overlap:
                violations.append("allergen_conflict")
                for code in overlap:
                    violations.append(f"allergen:{code}")

    return SafetyResult(allowed=not violations, violations=tuple(violations))
