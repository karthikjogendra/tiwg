"""Idempotent dataset seed script for Twiggy Genie."""

import json
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.models import Dish, DishAddon, Restaurant

ADDONS_CATALOG: list[dict] = [
    # Biryani pairings (extra piece, sides, drinks, dessert)
    {"id": "ADD_BIR_01", "cuisine": "Biryani", "dish_keyword": "biryani", "name": "Extra Chicken Piece", "category": "extra", "veg_type": "nonveg", "jain_friendly": False, "spice_level": 2, "allergens": [], "price": 89, "prep_minutes": 6},
    {"id": "ADD_BIR_02", "cuisine": "Biryani", "dish_keyword": "biryani", "name": "Extra Paneer Piece", "category": "extra", "veg_type": "veg", "jain_friendly": False, "spice_level": 2, "allergens": ["dairy"], "price": 79, "prep_minutes": 5},
    {"id": "ADD_BIR_03", "cuisine": "Biryani", "dish_keyword": "biryani", "name": "Burhani Raita", "category": "side", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": ["dairy"], "price": 49, "prep_minutes": 3},
    {"id": "ADD_BIR_04", "cuisine": "Biryani", "dish_keyword": "biryani", "name": "Mirchi ka Salan", "category": "side", "veg_type": "veg", "jain_friendly": False, "spice_level": 3, "allergens": ["peanut", "sesame"], "price": 45, "prep_minutes": 4},
    {"id": "ADD_BIR_05", "cuisine": "Biryani", "dish_keyword": None, "name": "Masala Chaas", "category": "drink", "veg_type": "veg", "jain_friendly": True, "spice_level": 1, "allergens": ["dairy"], "price": 39, "prep_minutes": 2},
    {"id": "ADD_BIR_06", "cuisine": "Biryani", "dish_keyword": None, "name": "Thums Up (300ml)", "category": "drink", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": [], "price": 45, "prep_minutes": 1},
    {"id": "ADD_BIR_07", "cuisine": "Biryani", "dish_keyword": None, "name": "Gulab Jamun (2 pcs)", "category": "dessert", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": ["dairy", "gluten"], "price": 69, "prep_minutes": 3},
    # North Indian
    {"id": "ADD_NI_01", "cuisine": "North Indian", "dish_keyword": None, "name": "Butter Naan", "category": "side", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": ["dairy", "gluten"], "price": 55, "prep_minutes": 5},
    {"id": "ADD_NI_02", "cuisine": "North Indian", "dish_keyword": None, "name": "Garlic Naan", "category": "side", "veg_type": "veg", "jain_friendly": False, "spice_level": 1, "allergens": ["dairy", "gluten"], "price": 65, "prep_minutes": 5},
    {"id": "ADD_NI_03", "cuisine": "North Indian", "dish_keyword": None, "name": "Boondi Raita", "category": "side", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": ["dairy"], "price": 49, "prep_minutes": 3},
    {"id": "ADD_NI_04", "cuisine": "North Indian", "dish_keyword": None, "name": "Sweet Lassi", "category": "drink", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": ["dairy"], "price": 69, "prep_minutes": 3},
    {"id": "ADD_NI_05", "cuisine": "North Indian", "dish_keyword": None, "name": "Fresh Lime Soda", "category": "drink", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": [], "price": 45, "prep_minutes": 2},
    # South Indian
    {"id": "ADD_SI_01", "cuisine": "South Indian", "dish_keyword": None, "name": "Extra Medu Vada (1 pc)", "category": "extra", "veg_type": "veg", "jain_friendly": True, "spice_level": 1, "allergens": [], "price": 49, "prep_minutes": 5},
    {"id": "ADD_SI_02", "cuisine": "South Indian", "dish_keyword": "dosa", "name": "Extra Ghee & Podi", "category": "extra", "veg_type": "veg", "jain_friendly": True, "spice_level": 2, "allergens": ["dairy"], "price": 35, "prep_minutes": 2},
    {"id": "ADD_SI_03", "cuisine": "South Indian", "dish_keyword": None, "name": "Filter Coffee", "category": "drink", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": ["dairy"], "price": 49, "prep_minutes": 3},
    # Chinese
    {"id": "ADD_CH_01", "cuisine": "Chinese", "dish_keyword": None, "name": "Veg Spring Roll (2 pcs)", "category": "side", "veg_type": "veg", "jain_friendly": False, "spice_level": 1, "allergens": ["gluten", "soy"], "price": 99, "prep_minutes": 6},
    {"id": "ADD_CH_02", "cuisine": "Chinese", "dish_keyword": None, "name": "Chilli Garlic Dip", "category": "extra", "veg_type": "veg", "jain_friendly": False, "spice_level": 4, "allergens": ["soy"], "price": 29, "prep_minutes": 1},
    {"id": "ADD_CH_03", "cuisine": "Chinese", "dish_keyword": None, "name": "Iced Peach Tea", "category": "drink", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": [], "price": 59, "prep_minutes": 2},
    # Street Food
    {"id": "ADD_SF_01", "cuisine": "Street Food", "dish_keyword": "pav", "name": "Extra Butter Pav (2 pcs)", "category": "extra", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": ["dairy", "gluten"], "price": 39, "prep_minutes": 3},
    {"id": "ADD_SF_02", "cuisine": "Street Food", "dish_keyword": None, "name": "Masala Nimbu Pani", "category": "drink", "veg_type": "veg", "jain_friendly": True, "spice_level": 1, "allergens": [], "price": 35, "prep_minutes": 2},
    # Seafood
    {"id": "ADD_SEA_01", "cuisine": "Seafood", "dish_keyword": None, "name": "Extra Fish Fry Piece", "category": "extra", "veg_type": "nonveg", "jain_friendly": False, "spice_level": 3, "allergens": ["fish"], "price": 119, "prep_minutes": 8},
    {"id": "ADD_SEA_02", "cuisine": "Seafood", "dish_keyword": None, "name": "Sol Kadhi", "category": "drink", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": [], "price": 59, "prep_minutes": 2},
    # Healthy
    {"id": "ADD_HL_01", "cuisine": "Healthy", "dish_keyword": None, "name": "Roasted Pumpkin & Flax Seeds", "category": "extra", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": [], "price": 45, "prep_minutes": 1},
    {"id": "ADD_HL_02", "cuisine": "Healthy", "dish_keyword": None, "name": "Cold-Pressed Green Juice", "category": "drink", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": [], "price": 89, "prep_minutes": 2},
    # Desserts
    {"id": "ADD_DES_01", "cuisine": "Desserts", "dish_keyword": None, "name": "Vanilla Bean Scoop", "category": "extra", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": ["dairy"], "price": 55, "prep_minutes": 2},
    {"id": "ADD_DES_02", "cuisine": "Desserts", "dish_keyword": None, "name": "Espresso Shot", "category": "drink", "veg_type": "veg", "jain_friendly": True, "spice_level": 0, "allergens": [], "price": 65, "prep_minutes": 2},
]


def seed_addons(db: Session) -> int:
    for row in ADDONS_CATALOG:
        db.merge(DishAddon(**row))
    return len(ADDONS_CATALOG)


def normalize_allergens(raw: list[str] | str | None) -> list[str]:
    if not raw:
        return []
    items = raw.split(";") if isinstance(raw, str) else raw
    return sorted({a.strip().lower() for a in items if a and a.strip()})


def seed_database(db: Session, data_dir: Path | None = None) -> tuple[int, int]:
    root = data_dir or settings.resolved_data_dir
    restaurants = json.loads((root / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((root / "dishes.json").read_text(encoding="utf-8"))

    for row in restaurants:
        db.merge(
            Restaurant(
                id=row["id"],
                name=row["name"],
                city=row["city"],
                cuisine=row["cuisine"],
                description=row.get("description"),
                lat=float(row["lat"]),
                lng=float(row["lng"]),
                rating=float(row["rating"]),
                open_hours=row["open_hours"],
                is_open=bool(row["is_open"]),
                price_band=int(row["price_band"]),
            )
        )
    db.flush()

    for row in dishes:
        spice = int(row["spice_level"])
        if spice < 0 or spice > 5:
            raise ValueError(f"Invalid spice_level {spice} for dish {row['id']}")
        db.merge(
            Dish(
                id=row["id"],
                restaurant_id=row["restaurant_id"],
                name=row["name"],
                veg_type=row["veg_type"],
                jain_friendly=bool(row["jain_friendly"]),
                spice_level=spice,
                allergens=normalize_allergens(row.get("allergens")),
                price=int(row["price"]),
                prep_minutes=int(row["prep_minutes"]),
                rating=float(row["rating"]),
            )
        )

    seed_addons(db)
    db.commit()
    return len(restaurants), len(dishes)


if __name__ == "__main__":
    with SessionLocal() as session:
        r_count, d_count = seed_database(session)
        print(f"Seeded {r_count} restaurants and {d_count} dishes (idempotent).")
