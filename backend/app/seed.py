"""Idempotent dataset seeder for restaurants, dishes, hours, and allergens.

Run: python -m app.seed
Restaurant/menu text (including prompt injections) is stored strictly as data.
"""

from __future__ import annotations

import argparse
import json
import logging
from datetime import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import ALLOWED_ALLERGENS, settings
from app.db.session import SessionLocal
from app.models.catalog import Dish, DishAllergen, Restaurant, RestaurantHour
from app.models.user import Allergen
from app.services.auth_service import ALLERGEN_DISPLAY_NAMES
from app.services.availability import parse_open_hours

logger = logging.getLogger(__name__)

ALLOWED_OPEN_HOURS = {"10:00-23:00", "18:00-02:00"}
ALLOWED_VEG_TYPES = {"veg", "egg", "nonveg"}


def _required(record: dict[str, Any], key: str, context: str) -> Any:
    if key not in record or record[key] is None:
        raise ValueError(f"Missing required field '{key}' in {context}")
    return record[key]


def parse_allergens(raw: Any, context: str) -> tuple[list[str], bool]:
    """Return (normalized known allergen codes, allergens_complete flag).

    Missing/null allergen information is marked incomplete so safety checks
    treat the dish conservatively for users with allergens.
    """
    if raw is None:
        return [], False
    if isinstance(raw, str):
        items = [p.strip() for p in raw.split(";") if p.strip()]
    elif isinstance(raw, list):
        items = [str(p).strip() for p in raw if str(p).strip()]
    else:
        raise ValueError(f"Malformed allergens field in {context}: {raw!r}")

    codes: list[str] = []
    complete = True
    for item in items:
        code = item.lower().replace(" ", "_")
        aliases = {"peanuts": "peanut", "tree_nuts": "tree_nut", "soya": "soy", "eggs": "egg"}
        code = aliases.get(code, code)
        if code not in ALLOWED_ALLERGENS:
            logger.warning(
                "Unknown allergen '%s' in %s (marking dish allergen info incomplete)", item, context
            )
            complete = False
            continue
        if code not in codes:
            codes.append(code)
    return codes, complete


def _decimal(value: Any, context: str, field: str) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid decimal '{value}' for {field} in {context}") from exc


def seed(db: Session, dataset_path: Path) -> dict[str, int]:
    restaurants_path = dataset_path / "restaurants.json"
    dishes_path = dataset_path / "dishes.json"
    if not restaurants_path.is_file() or not dishes_path.is_file():
        raise FileNotFoundError(f"Dataset JSON files not found under {dataset_path}")
    restaurants = json.loads(restaurants_path.read_text(encoding="utf-8"))
    dishes = json.loads(dishes_path.read_text(encoding="utf-8"))

    # Seed canonical allergen vocabulary first.
    existing_allergens = set(db.scalars(select(Allergen.code)).all())
    for code, display in ALLERGEN_DISPLAY_NAMES.items():
        if code not in existing_allergens:
            db.add(Allergen(code=code, display_name=display))
    db.flush()

    restaurant_ids: set[str] = set()
    for rec in restaurants:
        rid = str(_required(rec, "id", "restaurant"))
        label = f"restaurant {rid}"
        open_hours = str(_required(rec, "open_hours", label))
        if open_hours not in ALLOWED_OPEN_HOURS:
            raise ValueError(f"Unexpected open_hours '{open_hours}' in {label}")
        open_time, close_time, is_overnight = parse_open_hours(open_hours)
        rating = _decimal(_required(rec, "rating", label), label, "rating")
        price_band = int(_required(rec, "price_band", label))
        if not (0 <= rating <= 5):
            raise ValueError(f"Rating out of range in {label}: {rating}")
        if not (1 <= price_band <= 4):
            raise ValueError(f"Price band out of range in {label}: {price_band}")

        rest = db.get(Restaurant, rid)
        if rest is None:
            rest = Restaurant(id=rid)
            db.add(rest)
        rest.name = str(_required(rec, "name", label))
        rest.city = str(_required(rec, "city", label))
        rest.cuisine = str(_required(rec, "cuisine", label))
        rest.description = rec.get("description")  # untrusted data only
        rest.lat = float(_required(rec, "lat", label))
        rest.lng = float(_required(rec, "lng", label))
        rest.rating = rating
        rest.is_open = bool(_required(rec, "is_open", label))
        rest.source_open_hours = open_hours
        rest.price_band = price_band
        db.flush()

        db.execute(delete(RestaurantHour).where(RestaurantHour.restaurant_id == rid))
        for day in range(7):
            db.add(
                RestaurantHour(
                    restaurant_id=rid,
                    day_of_week=day,
                    open_time=open_time,
                    close_time=close_time,
                    is_overnight=is_overnight,
                )
            )
        restaurant_ids.add(rid)
    db.commit()

    dish_ids: set[str] = set()
    for idx, rec in enumerate(dishes, start=1):
        did = str(_required(rec, "id", "dish"))
        label = f"dish {did}"
        rid = str(_required(rec, "restaurant_id", label))
        if rid not in restaurant_ids:
            raise ValueError(f"Dish {did} references unknown restaurant {rid}")
        veg_type = str(_required(rec, "veg_type", label))
        if veg_type not in ALLOWED_VEG_TYPES:
            raise ValueError(f"Unexpected veg_type '{veg_type}' in {label}")
        jain_friendly = bool(_required(rec, "jain_friendly", label))
        if jain_friendly and veg_type != "veg":
            raise ValueError(f"jain_friendly=true on non-veg dish {did}")
        spice_level = int(_required(rec, "spice_level", label))
        prep_minutes = int(_required(rec, "prep_minutes", label))
        price = _decimal(_required(rec, "price", label), label, "price")
        rating = _decimal(_required(rec, "rating", label), label, "rating")
        # 430 source dishes have spice_level 0 (mild); preserve it rather than rewriting data.
        if not (0 <= spice_level <= 5):
            raise ValueError(f"Spice level out of range in {label}: {spice_level}")
        if prep_minutes <= 0 or price < 0 or not (0 <= rating <= 5):
            raise ValueError(f"Invalid numeric attribute in {label}")
        allergen_codes, allergens_complete = parse_allergens(rec.get("allergens"), label)

        dish = db.get(Dish, did)
        if dish is None:
            dish = Dish(id=did)
            db.add(dish)
        dish.restaurant_id = rid
        dish.name = str(_required(rec, "name", label))
        dish.veg_type = veg_type
        dish.jain_friendly = jain_friendly
        dish.spice_level = spice_level
        dish.price = price
        dish.prep_minutes = prep_minutes
        dish.rating = rating
        dish.allergens_complete = allergens_complete
        db.flush()

        db.execute(delete(DishAllergen).where(DishAllergen.dish_id == did))
        for code in allergen_codes:
            db.add(DishAllergen(dish_id=did, allergen_code=code))
        dish_ids.add(did)
        if idx % 500 == 0:
            db.commit()
    db.commit()
    return {
        "restaurants": len(restaurant_ids),
        "restaurant_hours": len(restaurant_ids) * 7,
        "dishes": len(dish_ids),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Twiggy Genie catalog from dataset JSON")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=settings.dataset_path,
        help="Path to twiggy_genie_v1_dataset directory",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    db = SessionLocal()
    try:
        counts = seed(db, args.dataset)
        logger.info("Seed complete (re-running is idempotent): %s", counts)
    finally:
        db.close()


if __name__ == "__main__":
    main()
