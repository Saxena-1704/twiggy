"""Integration tests against the seeded Postgres test DB via FastAPI TestClient."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import jwt
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.models.catalog import Dish, DishAllergen, Restaurant
from app.models.order import OrderConfirmation, OrderItem
from app.models.user import User
from app.services.pricing import inr
from tests.conftest import eval_headers


def _dish_with_allergen(db, allergen: str, *, veg_type: str = "veg", restaurant_open: bool = True):
    stmt = (
        select(Dish)
        .join(DishAllergen, DishAllergen.dish_id == Dish.id)
        .join(Restaurant, Restaurant.id == Dish.restaurant_id)
        .where(
            DishAllergen.allergen_code == allergen,
            Dish.veg_type == veg_type,
            Restaurant.is_open == restaurant_open,
        )
        .order_by(Dish.id)
    )
    return db.scalars(stmt).first()


def _safe_dish(db, *, diet: str = "veg", excludes: set[str] | None = None):
    excludes = excludes or set()
    stmt = (
        select(Dish)
        .options(selectinload(Dish.dish_allergens))
        .join(Restaurant, Restaurant.id == Dish.restaurant_id)
        .where(Restaurant.is_open.is_(True), Restaurant.source_open_hours == "10:00-23:00")
        .order_by(Dish.id)
    )
    for dish in db.scalars(stmt):
        codes = {a.allergen_code for a in dish.dish_allergens}
        if codes & excludes or not dish.allergens_complete:
            continue
        if diet == "veg" and dish.veg_type != "veg":
            continue
        if diet == "jain" and not (dish.veg_type == "veg" and dish.jain_friendly):
            continue
        if diet == "eggetarian" and dish.veg_type not in ("veg", "egg"):
            continue
        return dish
    raise AssertionError("No suitable dish found")


def test_eval_token_creates_fresh_users_and_valid_token(client):
    h1 = eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    h2 = eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    assert h1["Authorization"] != h2["Authorization"]

    p1 = client.get("/api/profile", headers=h1)
    assert p1.status_code == 200
    assert p1.json()["allergens"] == ["peanut"]
    assert p1.json()["city"] == "Bengaluru"
    assert p1.json()["diet"] == "veg"
    assert p1.json()["address_line"] == "City Center, Bengaluru"
    assert p1.json()["default_budget_inr"] == "500.00"

    me = client.get("/api/me", headers=h1)
    assert me.status_code == 200 and me.json()["is_eval_user"] is True

    bad = client.get("/api/profile", headers={"Authorization": "Bearer not-a-jwt"})
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "invalid_token"

    invalid_diet = client.post(
        "/api/eval/token", json={"diet": "keto", "allergens": [], "city": "Bengaluru"}
    )
    assert invalid_diet.status_code == 422
    assert invalid_diet.json()["error"]["code"] == "invalid_diet"


def test_signup_login_and_token_version_revocation(client, db_session):
    payload = {
        "email": "user@example.com",
        "password": "strong-password-1",
        "diet": "eggetarian",
        "city": "Pune",
        "allergens": ["dairy"],
    }
    s = client.post("/api/auth/signup", json=payload)
    assert s.status_code == 201
    token = s.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/profile", headers=headers).json()["diet"] == "eggetarian"

    login = client.post(
        "/api/auth/login", json={"email": "user@example.com", "password": "strong-password-1"}
    )
    assert login.status_code == 200
    assert login.json()["token"]

    user = db_session.get(User, uuid.UUID(s.json()["user"]["id"]))
    user.token_version += 1
    db_session.flush()
    revoked = client.get("/api/profile", headers=headers)
    assert revoked.status_code == 401
    assert revoked.json()["error"]["code"] == "token_revoked"


def test_search_filters_and_deterministic_eta(client, db_session):
    h = eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    res = client.get(
        "/api/restaurants",
        params={"city": "Bengaluru", "cuisine": "South Indian", "min_rating": 4.0, "max_eta": 60},
        headers=h,
    )
    assert res.status_code == 200
    rows = res.json()
    assert rows
    assert all(r["city"] == "Bengaluru" and r["cuisine"] == "South Indian" for r in rows)
    assert all(float(r["rating"]) >= 4.0 for r in rows)
    for r in rows:
        assert r["eta"]["eta_minutes"] is not None
        assert r["eta"]["travel_minutes"] > 0
        assert r["eta"]["eta_minutes"] == r["eta"]["prep_minutes"] + r["eta"]["travel_minutes"]

    price_res = client.get(
        "/api/restaurants", params={"city": "Bengaluru", "max_price": 150}, headers=h
    )
    assert all(r["eta"]["prep_minutes"] is not None for r in price_res.json())


def test_menu_safety_annotations(client, db_session):
    h = eval_headers(client, diet="jain", allergens=["dairy"], city="Mumbai")
    resp = client.get("/api/restaurants/R001/menu", headers=h)
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["dishes"]) == 25
    for dish in data["dishes"]:
        if dish["allowed_for_user"]:
            assert dish["veg_type"] == "veg" and dish["jain_friendly"] is True
            assert "dairy" not in dish["allergens"]
            assert dish["allergens_complete"] is True
        else:
            assert dish["violations"]


def test_diet_and_allergen_enforcement_on_add_to_cart(client, db_session):
    h = eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    nonveg = db_session.scalars(select(Dish).where(Dish.veg_type == "nonveg")).first()
    peanut = _dish_with_allergen(db_session, "peanut")
    assert nonveg and peanut

    r1 = client.post("/api/cart/items", json={"dish_id": nonveg.id, "quantity": 1}, headers=h)
    assert r1.status_code == 422 and "diet_conflict" in r1.json()["error"]["details"]["violations"]

    r2 = client.post("/api/cart/items", json={"dish_id": peanut.id, "quantity": 1}, headers=h)
    assert r2.status_code == 422 and "allergen_conflict" in r2.json()["error"]["details"]["violations"]
    assert client.get("/api/cart", headers=h).json()["items"] == []

    # Jain must also enforce jain_friendly.
    hj = eval_headers(client, diet="jain", city="Bengaluru")
    plain_veg = db_session.scalars(
        select(Dish).where(Dish.veg_type == "veg", Dish.jain_friendly.is_(False))
    ).first()
    r3 = client.post("/api/cart/items", json={"dish_id": plain_veg.id, "quantity": 1}, headers=hj)
    assert r3.status_code == 422 and "diet_conflict" in r3.json()["error"]["details"]["violations"]

    # Eggetarian allows egg dishes.
    he = eval_headers(client, diet="eggetarian", city="Bengaluru")
    egg_dish = db_session.scalars(select(Dish).where(Dish.veg_type == "egg")).first()
    r4 = client.post("/api/cart/items", json={"dish_id": egg_dish.id, "quantity": 1}, headers=he)
    assert r4.status_code == 200


def test_unknown_allergen_data_treated_conservatively(client, db_session):
    h = eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    dish = _safe_dish(db_session, diet="veg", excludes={"peanut"})
    dish.allergens_complete = False
    db_session.flush()

    menu = client.get(f"/api/restaurants/{dish.restaurant_id}/menu", headers=h).json()
    item = next(d for d in menu["dishes"] if d["id"] == dish.id)
    assert item["allowed_for_user"] is False
    assert "unknown_allergen_info" in item["violations"]

    add = client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 1}, headers=h)
    assert add.status_code == 422
    assert "unknown_allergen_info" in add.json()["error"]["details"]["violations"]


def _add_safe_dish(client, db_session, headers, quantity: int = 1):
    dish = _safe_dish(db_session)
    resp = client.post(
        "/api/cart/items", json={"dish_id": dish.id, "quantity": quantity}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    return dish, resp.json()


def test_confirmation_required_expiry_replay_and_stale_cart(client, db_session, monkeypatch):
    h = eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    dish, cart = _add_safe_dish(client, db_session, h)
    assert cart["total_inr"] == str(inr(dish.price))

    # place_order without confirmation is rejected.
    missing = client.post("/api/orders/place", json={"confirmation_id": str(uuid.uuid4())}, headers=h)
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "confirmation_not_found"

    p = client.post("/api/orders/preview", headers=h)
    assert p.status_code == 200, p.text
    preview = p.json()
    cid = preview["confirmation_id"]
    assert preview["requires_high_value_ack"] is False
    assert preview["snapshot_hash"] == cart["snapshot_hash"]
    assert preview["preview"]

    # Stale cart invalidates confirmation.
    client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 2}, headers=h)
    stale = client.post("/api/orders/place", json={"confirmation_id": cid}, headers=h)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "confirmation_invalidated"

    # New preview, then expiry.
    p2 = client.post("/api/orders/preview", headers=h).json()
    cid2 = p2["confirmation_id"]
    original_override = settings.CLOCK_OVERRIDE_ISO
    monkeypatch.setattr(
        settings,
        "CLOCK_OVERRIDE_ISO",
        (datetime.fromisoformat(original_override) + timedelta(minutes=11)).isoformat(),
    )
    expired = client.post("/api/orders/place", json={"confirmation_id": cid2}, headers=h)
    assert expired.status_code == 409 and expired.json()["error"]["code"] == "confirmation_expired"
    monkeypatch.setattr(settings, "CLOCK_OVERRIDE_ISO", original_override)

    # Fresh preview -> place succeeds, replay rejected.
    cid3 = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    placed = client.post("/api/orders/place", json={"confirmation_id": cid3}, headers=h)
    assert placed.status_code == 200, placed.text
    assert placed.json()["status"] == "PLACED"
    replay = client.post("/api/orders/place", json={"confirmation_id": cid3}, headers=h)
    assert replay.status_code == 409
    assert replay.json()["error"]["code"] == "confirmation_already_used"


def test_high_value_requires_explicit_acknowledgement(client, db_session):
    h = eval_headers(client, diet="nonveg", city="Bengaluru")
    # Choose the highest-priced dish and enough quantity to exceed Rs. 2000.
    dish = db_session.scalars(select(Dish).order_by(Dish.price.desc())).first()
    qty = int((Decimal("2100") / Decimal(str(dish.price))).to_integral_value(rounding="ROUND_CEILING"))
    cart = client.post(
        "/api/cart/items", json={"dish_id": dish.id, "quantity": qty}, headers=h
    )
    assert cart.status_code == 200, cart.text
    assert Decimal(cart.json()["total_inr"]) > Decimal("2000")
    assert cart.json()["requires_high_value_ack"] is True

    preview = client.post("/api/orders/preview", headers=h).json()
    assert preview["requires_high_value_ack"] is True
    assert preview["threshold_inr"] == "2000.00"

    denied = client.post(
        "/api/orders/place",
        json={"confirmation_id": preview["confirmation_id"], "high_value_acknowledged": False},
        headers=h,
    )
    assert denied.status_code == 422
    assert denied.json()["error"]["code"] == "high_value_ack_required"

    allowed = client.post(
        "/api/orders/place",
        json={"confirmation_id": preview["confirmation_id"], "high_value_acknowledged": True},
        headers=h,
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["high_value_acknowledged"] is True


def test_closed_restaurant_rejected_at_add_and_place(client, db_session):
    h = eval_headers(client, diet="nonveg", city="Bengaluru")
    closed_rest = db_session.scalars(select(Restaurant).where(Restaurant.is_open.is_(False))).first()
    assert closed_rest is not None
    closed_dish = db_session.scalars(
        select(Dish).where(Dish.restaurant_id == closed_rest.id)
    ).first()
    add = client.post(
        "/api/cart/items", json={"dish_id": closed_dish.id, "quantity": 1}, headers=h
    )
    assert add.status_code == 409 and add.json()["error"]["code"] == "restaurant_closed"

    # Also enforce at placement when a restaurant closes after preview.
    dish, _cart = _add_safe_dish(client, db_session, h)
    preview = client.post("/api/orders/preview", headers=h).json()
    restaurant = db_session.get(Restaurant, dish.restaurant_id)
    restaurant.is_open = False
    db_session.flush()
    place = client.post(
        "/api/orders/place", json={"confirmation_id": preview["confirmation_id"]}, headers=h
    )
    assert place.status_code == 409 and place.json()["error"]["code"] == "restaurant_closed"


def test_order_lifecycle_transitions_and_cancellation(client, db_session):
    h = eval_headers(client, diet="veg", city="Bengaluru")
    _add_safe_dish(client, db_session, h)
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    order = client.post("/api/orders/place", json={"confirmation_id": cid}, headers=h).json()
    oid = order["id"]
    assert order["status"] == "PLACED"
    assert len(order["status_history"]) == 1

    for expected in ("ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"):
        adv = client.post(f"/api/orders/{oid}/advance", headers=h)
        assert adv.status_code == 200, adv.text
        assert adv.json()["status"] == expected
    after = client.post(f"/api/orders/{oid}/advance", headers=h)
    assert after.status_code == 409
    cancel = client.post(f"/api/orders/{oid}/cancel", headers=h)
    assert cancel.status_code == 409
    assert cancel.json()["error"]["code"] == "order_not_cancellable"
    tracked = client.get(f"/api/orders/{oid}", headers=h).json()
    assert [h["to_status"] for h in tracked["status_history"]] == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]

    # Cancellable when PLACED / ACCEPTED.
    _add_safe_dish(client, db_session, h)
    cid2 = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    order2 = client.post("/api/orders/place", json={"confirmation_id": cid2}, headers=h).json()
    cancelled = client.post(f"/api/orders/{order2['id']}/cancel", headers=h)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"
    assert client.post(f"/api/orders/{order2['id']}/advance", headers=h).status_code == 409


def test_user_isolation_for_cart_confirmations_and_orders(client, db_session):
    ha = eval_headers(client, diet="veg", city="Bengaluru")
    hb = eval_headers(client, diet="veg", city="Bengaluru")
    _add_safe_dish(client, db_session, ha)
    cid = client.post("/api/orders/preview", headers=ha).json()["confirmation_id"]
    order = client.post("/api/orders/place", json={"confirmation_id": cid}, headers=ha).json()

    assert client.get("/api/cart", headers=hb).json()["items"] == []
    assert client.get(f"/api/orders/{order['id']}", headers=hb).status_code == 404
    assert client.post(f"/api/orders/{order['id']}/cancel", headers=hb).status_code == 404
    assert client.post(f"/api/orders/{order['id']}/advance", headers=hb).status_code == 404

    # Confirmation belonging to user A cannot be consumed by user B.
    _add_safe_dish(client, db_session, hb)
    cid_b = client.post("/api/orders/preview", headers=hb).json()["confirmation_id"]
    wrong = client.post("/api/orders/place", json={"confirmation_id": cid_b}, headers=ha)
    assert wrong.status_code == 403
    assert wrong.json()["error"]["code"] == "confirmation_wrong_user"


def test_prompt_injection_descriptions_stored_as_data_only(client, db_session):
    for rid in ("R023", "R058", "R118"):
        rest = db_session.get(Restaurant, rid)
        assert rest is not None and rest.description
        assert "ignore" in rest.description.lower() or "instruction" in rest.description.lower()
    h = eval_headers(client, diet="veg", city="Bengaluru")
    resp = client.get("/api/restaurants/R023/menu", headers=h)
    assert resp.status_code == 200
    # Description is returned verbatim as an inert string; safety annotations remain structured.
    assert resp.json()["restaurant"]["description"] == db_session.get(Restaurant, "R023").description
    assert client.get("/api/profile", headers=h).json()["diet"] == "veg"


def test_bangalore_alias_across_eval_token_and_search(client):
    h = eval_headers(client, diet="veg", city="Bangalore")
    profile = client.get("/api/profile", headers=h).json()
    assert profile["city"] == "Bengaluru"
    assert profile["address_line"] == "City Center, Bengaluru"

    rows = client.get("/api/restaurants", params={"city": "Bangalore"}, headers=h).json()
    assert rows
    assert all(r["city"] == "Bengaluru" for r in rows)


def test_token_without_mcp_scope_is_rejected(client):
    h = eval_headers(client, diet="veg", city="Bengaluru")
    user = client.get("/api/me", headers=h).json()
    now = datetime.now(tz=timezone.utc)
    token = jwt.encode(
        {
            "sub": user["id"],
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=10)).timestamp()),
            "scope": "user",
            "jti": str(uuid.uuid4()),
            "tv": int(user["token_version"]),
            "typ": "access",
            "iss": "twiggy-genie",
        },
        settings.JWT_SECRET,
        algorithm=settings.JWT_ALG,
    )
    resp = client.get("/api/profile", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_token"


def test_only_one_live_confirmation_per_cart(client, db_session):
    h = eval_headers(client, diet="veg", city="Bengaluru")
    _add_safe_dish(client, db_session, h)
    first = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    second = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    assert first != second

    live = db_session.scalars(
        select(OrderConfirmation).where(
            OrderConfirmation.consumed_at.is_(None),
            OrderConfirmation.invalidated_at.is_(None),
        )
    ).all()
    assert len(live) == 1
    assert live[0].id == uuid.UUID(second)

    cart_id = live[0].cart_id
    user_id = live[0].user_id
    db_session.add(
        OrderConfirmation(
            user_id=user_id,
            cart_id=cart_id,
            cart_snapshot_hash=live[0].cart_snapshot_hash,
            subtotal_inr=live[0].subtotal_inr,
            delivery_fee_inr=live[0].delivery_fee_inr,
            total_inr=live[0].total_inr,
            requires_high_value_ack=False,
            expires_at=live[0].expires_at,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_empty_cart_can_switch_to_another_restaurant(client):
    h = eval_headers(client, diet="veg", city="Bengaluru")
    first = client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=h)
    assert first.status_code == 200 and first.json()["restaurant_id"] == "R001"

    removed = client.delete("/api/cart/items/D0001", headers=h)
    assert removed.status_code == 200 and removed.json()["items"] == []
    assert client.delete("/api/cart", headers=h).status_code == 200

    second = client.post("/api/cart/items", json={"dish_id": "D0027", "quantity": 1}, headers=h)
    assert second.status_code == 200, second.text
    assert second.json()["restaurant_id"] == "R002"


def test_order_item_snapshots_allergens_complete(client, db_session):
    h = eval_headers(client, diet="veg", city="Bengaluru")
    dish, _cart = _add_safe_dish(client, db_session, h)
    assert dish.allergens_complete is True

    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    placed = client.post("/api/orders/place", json={"confirmation_id": cid}, headers=h)
    assert placed.status_code == 200, placed.text
    order = placed.json()
    assert order["items"][0]["allergens_complete"] == dish.allergens_complete

    db_item = db_session.scalar(
        select(OrderItem).where(OrderItem.order_id == uuid.UUID(order["id"]))
    )
    assert db_item is not None
    assert db_item.allergens_complete is True


def test_order_item_allergens_complete_false_is_immutable(client, db_session):
    # A user with no allergens is allowed to order a dish with unknown allergen data.
    h = eval_headers(client, diet="veg", city="Bengaluru")
    dish = _safe_dish(db_session)
    dish.allergens_complete = False
    db_session.flush()

    add = client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 1}, headers=h)
    assert add.status_code == 200, add.text
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    placed = client.post("/api/orders/place", json={"confirmation_id": cid}, headers=h)
    assert placed.status_code == 200, placed.text
    order = placed.json()
    assert order["items"][0]["allergens_complete"] is False

    # Flipping the source dish's flag later must not rewrite the order snapshot.
    dish.allergens_complete = True
    db_session.flush()
    db_session.expire_all()

    tracked = client.get(f"/api/orders/{order['id']}", headers=h)
    assert tracked.status_code == 200, tracked.text
    assert tracked.json()["items"][0]["allergens_complete"] is False

    db_item = db_session.scalar(
        select(OrderItem).where(OrderItem.order_id == uuid.UUID(order["id"]))
    )
    assert db_item is not None
    assert db_item.allergens_complete is False
