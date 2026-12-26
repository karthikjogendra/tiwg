"""Safety-filtered recommendation engine: cart pairings, user history, and late-night/popular picks."""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.clock import IST, get_now, is_restaurant_open_now
from app.models import Cart, CartAddon, CartItem, Dish, DishAddon, Order, OrderCoOccurrence, Profile, Restaurant
from app.safety import SafetyViolation, SessionLimits, validate_addon_for_user, validate_dish_for_user
from app.services.catalog import dish_eta_minutes, haversine_km
from app.services.pricing import FREE_DELIVERY_THRESHOLD_RS


def get_cart_upsells(
    db: Session,
    profile: Profile,
    cart: Cart,
    *,
    limits: SessionLimits | None = None,
    limit: int = 4,
) -> dict:
    """Recommend safe add-ons (extra piece, sides, drinks, desserts) for the active cart."""
    if cart.restaurant_id is None:
        return {
            "free_delivery_threshold_rs": FREE_DELIVERY_THRESHOLD_RS,
            "amount_for_free_delivery_rs": 0,
            "free_delivery_within_budget": True,
            "addons": [],
        }

    restaurant = db.get(Restaurant, cart.restaurant_id)
    if restaurant is None:
        return {
            "free_delivery_threshold_rs": FREE_DELIVERY_THRESHOLD_RS,
            "amount_for_free_delivery_rs": 0,
            "free_delivery_within_budget": True,
            "addons": [],
        }

    dish_rows = db.scalars(select(CartItem).where(CartItem.cart_id == cart.id)).all()
    addon_rows = db.scalars(select(CartAddon).where(CartAddon.cart_id == cart.id)).all()
    if not dish_rows:
        return {
            "free_delivery_threshold_rs": FREE_DELIVERY_THRESHOLD_RS,
            "amount_for_free_delivery_rs": 0,
            "free_delivery_within_budget": True,
            "addons": [],
        }

    subtotal = sum(i.unit_price * i.quantity for i in dish_rows) + sum(
        a.unit_price * a.quantity for a in addon_rows
    )
    free_threshold = FREE_DELIVERY_THRESHOLD_RS
    delta = max(0, free_threshold - subtotal)
    budget_cap = limits.max_total if (limits and limits.max_total is not None) else profile.default_budget
    free_delivery_within_budget = budget_cap is None or free_threshold <= budget_cap

    in_cart_addon_ids = {a.addon_id for a in addon_rows}
    cart_dishes = db.scalars(select(Dish).where(Dish.id.in_([i.dish_id for i in dish_rows]))).all()
    dish_text = " ".join(d.name.lower() for d in cart_dishes)

    # Pull co-occurrence counts from prior orders for these dishes.
    co_counts: Counter[str] = Counter()
    if cart_dishes:
        co_rows = db.scalars(
            select(OrderCoOccurrence).where(
                OrderCoOccurrence.dish_id.in_([d.id for d in cart_dishes]),
                OrderCoOccurrence.paired_type == "addon",
            )
        ).all()
        for r in co_rows:
            co_counts[r.paired_id] += r.count

    candidates = db.scalars(
        select(DishAddon).where(DishAddon.cuisine == restaurant.cuisine)
    ).all()

    scored: list[tuple[float, DishAddon]] = []
    for addon in candidates:
        if addon.id in in_cart_addon_ids:
            continue
        if addon.dish_keyword and addon.dish_keyword.lower() not in dish_text:
            continue
        if budget_cap is not None and (subtotal + addon.price) > budget_cap:
            continue
        try:
            validate_addon_for_user(profile, addon, limits=limits)
        except SafetyViolation:
            continue
        score = float(co_counts.get(addon.id, 0) * 10)
        if addon.dish_keyword and addon.dish_keyword.lower() in dish_text:
            score += 5.0
        # Boost items that help bridge a small free-delivery gap.
        if 0 < delta <= 150 and addon.price >= delta:
            score += 4.0
        # Slight preference for extras/sides/drinks before desserts.
        cat_bonus = {"extra": 3.0, "side": 2.5, "drink": 2.0, "dessert": 1.0}.get(addon.category, 0.0)
        scored.append((score + cat_bonus, addon))

    scored.sort(key=lambda pair: (-pair[0], pair[1].price, pair[1].id))
    selected = [addon for _, addon in scored[:limit]]

    return {
        "free_delivery_threshold_rs": free_threshold,
        "amount_for_free_delivery_rs": delta,
        "free_delivery_within_budget": free_delivery_within_budget,
        "addons": [
            {
                "id": a.id,
                "name": a.name,
                "category": a.category,
                "cuisine": a.cuisine,
                "veg_type": a.veg_type,
                "jain_friendly": a.jain_friendly,
                "spice_level": a.spice_level,
                "allergens": list(a.allergens or []),
                "price": a.price,
                "prep_minutes": a.prep_minutes,
            }
            for a in selected
        ],
    }


def get_personalized_feed(
    db: Session,
    profile: Profile,
    *,
    now_utc: datetime | None = None,
    limit: int = 4,
) -> dict:
    """Return safe 'your_usual' from past orders and 'popular_picks' (late-night aware)."""
    now = now_utc or get_now()
    ist_hour = now.astimezone(IST).hour
    is_late_night = ist_hour >= 22 or ist_hour < 3
    time_slot_label = "Popular late-night picks" if is_late_night else "Most ordered near you"

    open_rests = {
        r.id: r
        for r in db.scalars(
            select(Restaurant).where(Restaurant.city == profile.city, Restaurant.is_open.is_(True))
        ).all()
        if is_restaurant_open_now(bool(r.is_open), str(r.open_hours), now)
    }
    if not open_rests:
        return {"your_usual": [], "time_slot_label": time_slot_label, "popular_picks": []}

    # 1) "Order again (Your usual)" from user's past orders
    past_orders = db.scalars(
        select(Order).where(Order.user_id == profile.user_id).order_by(Order.placed_at.desc()).limit(25)
    ).all()
    dish_freq: Counter[str] = Counter()
    for o in past_orders:
        for it in o.items:
            if it.get("item_type", "dish") == "dish":
                dish_freq[it["dish_id"]] += int(it.get("quantity", 1))

    your_usual: list[dict] = []
    if dish_freq:
        ordered_dishes = {
            d.id: d for d in db.scalars(select(Dish).where(Dish.id.in_(list(dish_freq.keys())))).all()
        }
        for dish_id, count in dish_freq.most_common():
            dish = ordered_dishes.get(dish_id)
            if dish is None or dish.restaurant_id not in open_rests:
                continue
            rest = open_rests[dish.restaurant_id]
            try:
                validate_dish_for_user(db, profile, rest, dish, now_utc=now)
            except SafetyViolation:
                continue
            dist = haversine_km(profile.lat, profile.lng, float(rest.lat), float(rest.lng))
            dish_eta = dish_eta_minutes(dish.prep_minutes, dist)
            travel_min = max(0, dish_eta - dish.prep_minutes)
            your_usual.append(
                {
                    "dish_id": dish.id,
                    "name": dish.name,
                    "restaurant_id": rest.id,
                    "restaurant_name": rest.name,
                    "cuisine": rest.cuisine,
                    "veg_type": dish.veg_type,
                    "jain_friendly": dish.jain_friendly,
                    "spice_level": dish.spice_level,
                    "allergens": list(dish.allergens or []),
                    "price": dish.price,
                    "rating": dish.rating,
                    "prep_minutes": dish.prep_minutes,
                    "travel_minutes": travel_min,
                    "eta_minutes": dish_eta,
                    "order_count": count,
                }
            )
            if len(your_usual) >= limit:
                break

    # 2) Popular / late-night picks using OrderCoOccurrence popularity + restaurant/dish rating
    pop_rows = db.execute(
        select(OrderCoOccurrence.dish_id, func.sum(OrderCoOccurrence.count).label("cnt"))
        .group_by(OrderCoOccurrence.dish_id)
        .order_by(func.sum(OrderCoOccurrence.count).desc())
        .limit(40)
    ).all()
    pop_map = {r[0]: int(r[1]) for r in pop_rows}

    candidate_dishes = db.scalars(
        select(Dish)
        .where(Dish.restaurant_id.in_(list(open_rests.keys())))
        .order_by(Dish.rating.desc(), Dish.prep_minutes.asc())
        .limit(120)
    ).all()

    scored_picks: list[tuple[float, Dish, Restaurant]] = []
    seen_rests: set[str] = set()
    for dish in candidate_dishes:
        rest = open_rests[dish.restaurant_id]
        try:
            validate_dish_for_user(db, profile, rest, dish, now_utc=now)
        except SafetyViolation:
            continue
        late_bonus = 2.0 if (is_late_night and "02:00" in rest.open_hours) else 0.0
        pop_bonus = min(5.0, pop_map.get(dish.id, 0) * 0.5)
        score = float(dish.rating) + float(rest.rating) * 0.5 + late_bonus + pop_bonus
        scored_picks.append((score, dish, rest))

    scored_picks.sort(key=lambda t: (-t[0], t[1].price))
    popular_picks: list[dict] = []
    for _, dish, rest in scored_picks:
        if rest.id in seen_rests:
            continue
        seen_rests.add(rest.id)
        dist = haversine_km(profile.lat, profile.lng, float(rest.lat), float(rest.lng))
        dish_eta = dish_eta_minutes(dish.prep_minutes, dist)
        travel_min = max(0, dish_eta - dish.prep_minutes)
        popular_picks.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "restaurant_id": rest.id,
                "restaurant_name": rest.name,
                "cuisine": rest.cuisine,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "spice_level": dish.spice_level,
                "allergens": list(dish.allergens or []),
                "price": dish.price,
                "rating": dish.rating,
                "prep_minutes": dish.prep_minutes,
                "travel_minutes": travel_min,
                "eta_minutes": dish_eta,
            }
        )
        if len(popular_picks) >= limit:
            break

    return {
        "your_usual": your_usual,
        "time_slot_label": time_slot_label,
        "popular_picks": popular_picks,
    }
