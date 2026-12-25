"""Pure unit tests for deterministic rules (no database required)."""

from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.core.config import normalize_city
from app.core.errors import DomainError
from app.models.catalog import RestaurantHour
from app.models.enums import Diet, OrderStatus, VALID_STATUS_TRANSITIONS, VegType
from app.models.order import OrderConfirmation
from app.seed import parse_allergens
from app.services.availability import is_within_hours, parse_open_hours
from app.services.confirmation_service import assert_confirmation_usable
from app.services.eta import Coordinates, estimate_eta, haversine_km, travel_minutes
from app.services.pricing import (
    build_cart_snapshot_hash,
    calculate_totals,
    inr,
    requires_high_value_ack,
)
from app.services.safety import check_dish_safety, diet_allows

IST = ZoneInfo("Asia/Kolkata")


def test_haversine_and_travel_time():
    # Bengaluru centroid (12.9716, 77.5946) to R001 (13.04221, 77.61355) ~ 8.1 km
    km = haversine_km(12.9716, 77.5946, 13.04221, 77.61355)
    assert 7.9 < km < 8.3
    assert travel_minutes(km, 20.0) == 25  # ceil(8.115/20*60) = 25
    assert travel_minutes(0.0, 20.0) == 0


def test_eta_includes_travel_and_handles_missing_coords():
    est = estimate_eta(
        prep_minutes=10,
        restaurant_lat=13.04221,
        restaurant_lng=77.61355,
        user_coords=Coordinates(12.9716, 77.5946),
    )
    assert est.eta_minutes == 35
    assert est.travel_minutes == 25
    assert est.travel_unknown is False

    unknown = estimate_eta(
        prep_minutes=10,
        restaurant_lat=None,
        restaurant_lng=None,
        user_coords=None,
    )
    assert unknown.eta_minutes is None
    assert unknown.travel_unknown is True


def test_pricing_fixed_precision_and_threshold():
    totals = calculate_totals([(Decimal("123.45"), 3), (Decimal("10.00"), 2)])
    assert totals.subtotal_inr == Decimal("390.35")
    assert totals.delivery_fee_inr == Decimal("0.00")
    assert totals.total_inr == Decimal("390.35")
    assert requires_high_value_ack(Decimal("2000.00")) is False
    assert requires_high_value_ack(Decimal("2000.01")) is True
    assert inr("12.345") == Decimal("12.35")


def test_snapshot_hash_is_sensitive_to_cart_and_profile():
    common = {
        "user_id": uuid.uuid4(),
        "cart_id": uuid.uuid4(),
        "restaurant_id": "R001",
        "diet": "veg",
        "user_allergens": ["peanut"],
        "items": [{"dish_id": "D0001", "quantity": 1, "unit_price_inr": Decimal("343.00")}],
    }
    h1 = build_cart_snapshot_hash(**common)
    h2 = build_cart_snapshot_hash(**{**common, "items": [
        {"dish_id": "D0001", "quantity": 2, "unit_price_inr": Decimal("343.00")}
    ]})
    h3 = build_cart_snapshot_hash(**{**common, "diet": "jain"})
    h4 = build_cart_snapshot_hash(**{**common, "user_allergens": ["dairy"]})
    assert len(h1) == 64
    assert len({h1, h2, h3, h4}) == 4


def test_diet_rules_all_four_diets():
    assert diet_allows(Diet.VEG, VegType.VEG, False) is True
    assert diet_allows(Diet.VEG, VegType.EGG, False) is False
    assert diet_allows(Diet.JAIN, VegType.VEG, True) is True
    assert diet_allows(Diet.JAIN, VegType.VEG, False) is False
    assert diet_allows(Diet.EGGETARIAN, VegType.EGG, False) is True
    assert diet_allows(Diet.EGGETARIAN, VegType.NONVEG, False) is False
    assert diet_allows(Diet.NONVEG, VegType.NONVEG, False) is True
    assert diet_allows("unknown", VegType.VEG, True) is False


def test_allergen_and_unknown_info_conservatism():
    unsafe = check_dish_safety(
        user_diet="veg",
        user_allergens=["peanut"],
        veg_type="veg",
        jain_friendly=False,
        dish_allergens=["peanut"],
        allergens_complete=True,
    )
    assert not unsafe.allowed and "allergen_conflict" in unsafe.violations

    unknown = check_dish_safety(
        user_diet="veg",
        user_allergens=["peanut"],
        veg_type="veg",
        jain_friendly=False,
        dish_allergens=[],
        allergens_complete=False,
    )
    assert not unknown.allowed and "unknown_allergen_info" in unknown.violations

    # No user allergens: incomplete info is not a violation.
    ok = check_dish_safety(
        user_diet="veg",
        user_allergens=[],
        veg_type="veg",
        jain_friendly=False,
        dish_allergens=[],
        allergens_complete=False,
    )
    assert ok.allowed


def test_open_hours_parsing_and_boundaries():
    assert parse_open_hours("10:00-23:00") == (time(10, 0), time(23, 0), False)
    assert parse_open_hours("18:00-02:00") == (time(18, 0), time(2, 0), True)

    def rows(overnight: bool):
        return [
            RestaurantHour(
                restaurant_id="R001",
                day_of_week=d,
                open_time=time(18, 0) if overnight else time(10, 0),
                close_time=time(2, 0) if overnight else time(23, 0),
                is_overnight=overnight,
            )
            for d in range(7)
        ]

    assert is_within_hours(rows(False), datetime(2026, 6, 15, 10, 0, tzinfo=IST)) is True
    assert is_within_hours(rows(False), datetime(2026, 6, 15, 23, 0, tzinfo=IST)) is False
    assert is_within_hours(rows(True), datetime(2026, 6, 15, 1, 59, tzinfo=IST)) is True
    assert is_within_hours(rows(True), datetime(2026, 6, 15, 17, 59, tzinfo=IST)) is False
    assert is_within_hours(rows(True), datetime(2026, 6, 15, 18, 0, tzinfo=IST)) is True


def test_confirmation_validity_rules():
    now = datetime(2026, 6, 15, 13, 0, tzinfo=IST)
    user_id = uuid.uuid4()
    conf = OrderConfirmation(
        user_id=user_id,
        cart_id=uuid.uuid4(),
        cart_snapshot_hash="a" * 64,
        subtotal_inr=Decimal("100.00"),
        delivery_fee_inr=Decimal("0.00"),
        total_inr=Decimal("100.00"),
        requires_high_value_ack=False,
        expires_at=now + timedelta(minutes=10),
    )
    assert_confirmation_usable(conf, user_id=user_id, now=now)
    with pytest.raises(DomainError) as exc:
        assert_confirmation_usable(conf, user_id=uuid.uuid4(), now=now)
    assert exc.value.code == "confirmation_wrong_user"

    conf.expires_at = now - timedelta(seconds=1)
    with pytest.raises(DomainError) as exc:
        assert_confirmation_usable(conf, user_id=user_id, now=now)
    assert exc.value.code == "confirmation_expired"

    conf.expires_at = now + timedelta(minutes=10)
    conf.consumed_at = now
    with pytest.raises(DomainError) as exc:
        assert_confirmation_usable(conf, user_id=user_id, now=now)
    assert exc.value.code == "confirmation_already_used"

    conf.consumed_at = None
    conf.invalidated_at = now
    with pytest.raises(DomainError) as exc:
        assert_confirmation_usable(conf, user_id=user_id, now=now)
    assert exc.value.code == "confirmation_invalidated"


def test_status_transition_graph():
    assert VALID_STATUS_TRANSITIONS[OrderStatus.PLACED] == frozenset(
        {OrderStatus.ACCEPTED, OrderStatus.CANCELLED}
    )
    assert OrderStatus.DELIVERED not in VALID_STATUS_TRANSITIONS[OrderStatus.PLACED]
    assert VALID_STATUS_TRANSITIONS[OrderStatus.DELIVERED] == frozenset()
    assert VALID_STATUS_TRANSITIONS[OrderStatus.CANCELLED] == frozenset()


def test_seed_allergen_parsing():
    assert parse_allergens(None, "test")[1] is False
    codes, complete = parse_allergens(["peanuts", "tree_nuts"], "test")
    assert complete is True
    assert codes == ["peanut", "tree_nut"]
    codes, complete = parse_allergens(["peanuts", "tree_nuts", "unknown_x"], "test")
    assert complete is False
    assert codes == ["peanut", "tree_nut"]


def test_city_alias_normalization():
    assert normalize_city("Bangalore") == "Bengaluru"
    assert normalize_city("  BANGALORE ") == "Bengaluru"
    assert normalize_city("Madras") == "Chennai"
    assert normalize_city("New Delhi") == "Delhi"
    assert normalize_city("Atlantis") is None
