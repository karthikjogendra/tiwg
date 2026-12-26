"""Restaurant search, menu lookup, diet filtering, and ETA calculation."""

import math
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import normalize_allergens
from app.clock import get_now, is_restaurant_open_now
from app.models import Dish, Profile, Restaurant

DELIVERY_SPEED_KMH = 20.0
MAX_SEARCH_RESULTS = 10
DIET_RANK: dict[str, int] = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def travel_minutes(distance_km: float) -> int:
    return math.ceil((distance_km / DELIVERY_SPEED_KMH) * 60.0)


def dish_eta_minutes(prep_minutes: int, distance_km: float) -> int:
    return prep_minutes + travel_minutes(distance_km)


def cart_eta_minutes(prep_times: list[int], distance_km: float) -> int | None:
    if not prep_times:
        return None
    return max(prep_times) + travel_minutes(distance_km)


def diet_allows(diet: str, veg_type: str, jain_friendly: bool) -> bool:
    if diet == "nonveg":
        return True
    if diet == "eggetarian":
        return veg_type in ("veg", "egg")
    if diet == "veg":
        return veg_type == "veg"
    if diet == "jain":
        return veg_type == "veg" and bool(jain_friendly)
    return False


def tighter_diet(profile_diet: str, extra_diet: str | None) -> str:
    """Session or query diet may only tighten, never loosen, the profile diet."""
    if not extra_diet:
        return profile_diet
    if extra_diet not in DIET_RANK:
        raise ValueError(f"Unsupported diet: {extra_diet}")
    return extra_diet if DIET_RANK[extra_diet] > DIET_RANK[profile_diet] else profile_diet


def _dish_public_dict(dish: Dish, eta_min: int) -> dict:
    return {
        "id": dish.id,
        "name": dish.name,
        "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly,
        "spice_level": dish.spice_level,
        "allergens": list(dish.allergens or []),
        "price": dish.price,
        "prep_minutes": dish.prep_minutes,
        "rating": dish.rating,
        "eta_minutes": eta_min,
    }


def _restaurant_columns():
    # Explicitly project columns so `description` (which holds untrusted injections) is never loaded.
    return (
        Restaurant.id,
        Restaurant.name,
        Restaurant.city,
        Restaurant.cuisine,
        Restaurant.lat,
        Restaurant.lng,
        Restaurant.rating,
        Restaurant.open_hours,
        Restaurant.is_open,
        Restaurant.price_band,
    )


def search_restaurants(
    db: Session,
    profile: Profile,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    diet: str | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    exclude_allergens: list[str] | None = None,
    query: str | None = None,
    now_utc: datetime | None = None,
    limit: int = MAX_SEARCH_RESULTS,
) -> dict:
    capped_limit = min(max(limit, 1), MAX_SEARCH_RESULTS)
    if city and city.strip().lower() != profile.city.lower():
        return {"restaurants": [], "count": 0}

    eff_diet = tighter_diet(profile.diet, diet)
    blocked_allergens = set(normalize_allergens(profile.allergens)) | set(
        normalize_allergens(exclude_allergens)
    )
    now = now_utc or get_now()
    q_norm = (query or "").strip().lower()
    cuisine_norm = (cuisine or "").strip().lower()

    stmt = select(*_restaurant_columns()).where(
        Restaurant.city == profile.city,
        Restaurant.is_open.is_(True),
    )
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= min_rating)
    if cuisine_norm:
        stmt = stmt.where(Restaurant.cuisine.ilike(f"%{cuisine_norm}%"))

    rest_rows = db.execute(stmt).all()
    open_rests = []
    for row in rest_rows:
        if not is_restaurant_open_now(bool(row.is_open), str(row.open_hours), now):
            continue
        dist = haversine_km(profile.lat, profile.lng, float(row.lat), float(row.lng))
        open_rests.append((row, dist))

    if not open_rests:
        return {"restaurants": [], "count": 0}

    rest_ids = [r.id for r, _ in open_rests]
    dishes = db.scalars(select(Dish).where(Dish.restaurant_id.in_(rest_ids))).all()
    dishes_by_rest: dict[str, list[Dish]] = {rid: [] for rid in rest_ids}
    for dish in dishes:
        dishes_by_rest[dish.restaurant_id].append(dish)

    results: list[dict] = []
    for row, dist in open_rests:
        rest_name_matches = bool(q_norm and (q_norm in row.name.lower() or q_norm in row.cuisine.lower()))
        t_min = travel_minutes(dist)
        matching_dishes: list[dict] = []
        for d in dishes_by_rest[row.id]:
            if not diet_allows(eff_diet, d.veg_type, d.jain_friendly):
                continue
            d_allergens = set(normalize_allergens(d.allergens))
            if d_allergens & blocked_allergens:
                continue
            if max_price is not None and d.price > max_price:
                continue
            if min_spice is not None and d.spice_level < min_spice:
                continue
            if max_spice is not None and d.spice_level > max_spice:
                continue
            eta = d.prep_minutes + t_min
            if max_eta is not None and eta > max_eta:
                continue
            if q_norm and not rest_name_matches and q_norm not in d.name.lower():
                continue
            matching_dishes.append(_dish_public_dict(d, eta))

        if not matching_dishes:
            continue

        matching_dishes.sort(key=lambda item: (-item["rating"], item["eta_minutes"], item["price"], item["id"]))
        best_eta = min(item["eta_minutes"] for item in matching_dishes)
        results.append(
            {
                "id": row.id,
                "name": row.name,
                "city": row.city,
                "cuisine": row.cuisine,
                "rating": row.rating,
                "price_band": row.price_band,
                "open_hours": row.open_hours,
                "distance_km": round(dist, 2),
                "eta_minutes": best_eta,
                "matching_dishes": matching_dishes[:5],
            }
        )

    results.sort(key=lambda r: (-r["rating"], r["eta_minutes"], r["id"]))
    trimmed = results[:capped_limit]
    return {"restaurants": trimmed, "count": len(trimmed)}


def search_dishes(
    db: Session,
    profile: Profile,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    diet: str | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    exclude_allergens: list[str] | None = None,
    query: str | None = None,
    now_utc: datetime | None = None,
    limit: int = 180,
) -> dict:
    """Return safe, open-restaurant dishes in the user's city (up to 250)."""
    capped_limit = min(max(limit, 1), 250)
    if city and city.strip().lower() != profile.city.lower():
        return {"dishes": [], "count": 0}

    eff_diet = tighter_diet(profile.diet, diet)
    blocked_allergens = set(normalize_allergens(profile.allergens)) | set(
        normalize_allergens(exclude_allergens)
    )
    now = now_utc or get_now()
    q_norm = (query or "").strip().lower()
    cuisine_norm = (cuisine or "").strip().lower()

    stmt = select(*_restaurant_columns()).where(
        Restaurant.city == profile.city,
        Restaurant.is_open.is_(True),
    )
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= min_rating)
    if cuisine_norm:
        stmt = stmt.where(Restaurant.cuisine.ilike(f"%{cuisine_norm}%"))

    rest_rows = db.execute(stmt).all()
    open_rests = [
        (row, haversine_km(profile.lat, profile.lng, float(row.lat), float(row.lng)))
        for row in rest_rows
        if is_restaurant_open_now(bool(row.is_open), str(row.open_hours), now)
    ]
    if not open_rests:
        return {"dishes": [], "count": 0}

    rest_map = {r.id: (r, dist, travel_minutes(dist)) for r, dist in open_rests}
    dishes = db.scalars(select(Dish).where(Dish.restaurant_id.in_(list(rest_map.keys())))).all()

    items: list[dict] = []
    for d in dishes:
        if not diet_allows(eff_diet, d.veg_type, d.jain_friendly):
            continue
        if set(normalize_allergens(d.allergens)) & blocked_allergens:
            continue
        if max_price is not None and d.price > max_price:
            continue
        if min_spice is not None and d.spice_level < min_spice:
            continue
        if max_spice is not None and d.spice_level > max_spice:
            continue
        rest, _dist, t_min = rest_map[d.restaurant_id]
        eta = d.prep_minutes + t_min
        if max_eta is not None and eta > max_eta:
            continue
        if q_norm and q_norm not in d.name.lower() and q_norm not in rest.name.lower() and q_norm not in rest.cuisine.lower():
            continue
        entry = _dish_public_dict(d, eta)
        entry["dish_id"] = d.id
        entry["restaurant_name"] = rest.name
        entry["cuisine"] = rest.cuisine
        entry["travel_minutes"] = t_min
        items.append(entry)

    items.sort(key=lambda x: (-x["rating"], x["eta_minutes"], x["price"], x["id"]))
    trimmed = items[:capped_limit]
    return {"dishes": trimmed, "count": len(trimmed)}


def get_menu(
    db: Session,
    profile: Profile,
    restaurant_id: str,
    *,
    diet: str | None = None,
    exclude_allergens: list[str] | None = None,
    query: str | None = None,
    max_price: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    now_utc: datetime | None = None,
) -> dict:
    row = db.execute(select(*_restaurant_columns()).where(Restaurant.id == restaurant_id)).first()
    if row is None:
        raise LookupError(f"Restaurant not found: {restaurant_id}")

    now = now_utc or get_now()
    eff_diet = tighter_diet(profile.diet, diet)
    blocked_allergens = set(normalize_allergens(profile.allergens)) | set(
        normalize_allergens(exclude_allergens)
    )
    dist = haversine_km(profile.lat, profile.lng, float(row.lat), float(row.lng))
    t_min = travel_minutes(dist)
    open_now = is_restaurant_open_now(bool(row.is_open), str(row.open_hours), now)
    wrong_city = row.city.lower() != profile.city.lower()
    q_norm = (query or "").strip().lower()

    dishes = db.scalars(
        select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id)
    ).all()

    dish_items: list[dict] = []
    for d in dishes:
        if q_norm and q_norm not in d.name.lower():
            continue
        if max_price is not None and d.price > max_price:
            continue
        if min_spice is not None and d.spice_level < min_spice:
            continue
        if max_spice is not None and d.spice_level > max_spice:
            continue

        d_allergens = set(normalize_allergens(d.allergens))
        overlap = sorted(d_allergens & blocked_allergens)
        reason: str | None = None
        if wrong_city:
            reason = f"Restaurant is in {row.city}, not {profile.city}"
        elif not open_now:
            reason = "Restaurant is currently closed"
        elif overlap:
            reason = f"Contains allergen(s): {', '.join(overlap)}"
        elif not diet_allows(eff_diet, d.veg_type, d.jain_friendly):
            reason = f"Not compatible with {eff_diet} diet"

        item = _dish_public_dict(d, d.prep_minutes + t_min)
        item["allowed"] = reason is None
        item["blocked_reason"] = reason
        dish_items.append(item)

    return {
        "restaurant": {
            "id": row.id,
            "name": row.name,
            "city": row.city,
            "cuisine": row.cuisine,
            "rating": row.rating,
            "price_band": row.price_band,
            "open_hours": row.open_hours,
            "is_open_now": open_now,
            "distance_km": round(dist, 2),
            "travel_minutes": t_min,
        },
        "dishes": dish_items,
    }
