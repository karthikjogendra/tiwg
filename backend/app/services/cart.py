"""Single-restaurant cart service enforcing safety.py on every mutation."""

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.clock import get_now
from app.models import Cart, CartAddon, CartItem, Dish, DishAddon, Profile, Restaurant
from app.safety import (
    SafetyViolation,
    SessionLimits,
    evaluate_total_rules,
    validate_addon_for_user,
    validate_dish_for_user,
)
from app.services.catalog import cart_eta_minutes, haversine_km
from app.services.pricing import compute_bill_breakdown


def get_or_create_cart(db: Session, user_id: str) -> Cart:
    cart = db.scalar(select(Cart).where(Cart.user_id == user_id))
    if cart is None:
        cart = Cart(user_id=user_id, restaurant_id=None)
        db.add(cart)
        db.flush()
    return cart


def serialize_cart(
    db: Session,
    profile: Profile,
    cart: Cart,
    *,
    limits: SessionLimits | None = None,
) -> dict:
    items_rows = db.scalars(
        select(CartItem).where(CartItem.cart_id == cart.id).order_by(CartItem.id)
    ).all()
    addon_rows = db.scalars(
        select(CartAddon).where(CartAddon.cart_id == cart.id).order_by(CartAddon.id)
    ).all()
    if not items_rows or cart.restaurant_id is None:
        return {
            "restaurant_id": None,
            "restaurant_name": None,
            "items": [],
            "subtotal": 0,
            "bill_breakdown": None,
            "eta_minutes": None,
            "travel_minutes": None,
            "prep_minutes": None,
            "delivery_address": profile.address,
            "warnings": [],
            "requires_budget_ack": False,
            "requires_high_value_ack": False,
        }

    restaurant = db.execute(
        select(Restaurant.id, Restaurant.name, Restaurant.lat, Restaurant.lng).where(
            Restaurant.id == cart.restaurant_id
        )
    ).first()
    dish_ids = [item.dish_id for item in items_rows]
    dishes = {d.id: d for d in db.scalars(select(Dish).where(Dish.id.in_(dish_ids))).all()}
    addon_ids = [a.addon_id for a in addon_rows]
    addons_map = (
        {a.id: a for a in db.scalars(select(DishAddon).where(DishAddon.id.in_(addon_ids))).all()}
        if addon_ids
        else {}
    )

    items: list[dict] = []
    prep_times: list[int] = []
    subtotal = 0
    for item in items_rows:
        dish = dishes[item.dish_id]
        line_total = item.unit_price * item.quantity
        subtotal += line_total
        prep_times.append(dish.prep_minutes)
        items.append(
            {
                "dish_id": dish.id,
                "item_type": "dish",
                "name": dish.name,
                "quantity": item.quantity,
                "unit_price": item.unit_price,
                "line_total": line_total,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "spice_level": dish.spice_level,
                "allergens": list(dish.allergens or []),
                "prep_minutes": dish.prep_minutes,
            }
        )
    for row in addon_rows:
        addon = addons_map.get(row.addon_id)
        if addon is None:
            continue
        line_total = row.unit_price * row.quantity
        subtotal += line_total
        prep_times.append(addon.prep_minutes)
        items.append(
            {
                "dish_id": addon.id,
                "item_type": "addon",
                "name": addon.name,
                "quantity": row.quantity,
                "unit_price": row.unit_price,
                "line_total": line_total,
                "veg_type": addon.veg_type,
                "jain_friendly": addon.jain_friendly,
                "spice_level": addon.spice_level,
                "allergens": list(addon.allergens or []),
                "prep_minutes": addon.prep_minutes,
            }
        )

    eta_min = None
    travel_min = None
    max_prep = max(prep_times) if prep_times else None
    rest_name = None
    bill_breakdown = None
    if restaurant is not None:
        rest_name = restaurant.name
        dist = haversine_km(profile.lat, profile.lng, float(restaurant.lat), float(restaurant.lng))
        eta_min = cart_eta_minutes(prep_times, dist)
        travel_min = max(0, (eta_min or 0) - (max_prep or 0))
        bill_breakdown = compute_bill_breakdown(subtotal, dist)

    # Preview warnings without rejecting if user temporarily exceeded max_total (preview enforces it).
    warnings: list[str] = []
    requires_budget_ack = False
    requires_high_value_ack = False
    if profile.default_budget is not None and subtotal > profile.default_budget:
        requires_budget_ack = True
        warnings.append(
            f"Cart total ₹{subtotal} exceeds your profile budget of ₹{profile.default_budget}."
        )
    if subtotal > 2000:
        requires_high_value_ack = True
        warnings.append("High-value order: total exceeds ₹2,000 and requires a second explicit confirmation.")
    if limits and limits.max_total is not None and subtotal > limits.max_total:
        warnings.append(
            f"Cart total ₹{subtotal} exceeds your stated maximum of ₹{limits.max_total}."
        )

    return {
        "restaurant_id": cart.restaurant_id,
        "restaurant_name": rest_name,
        "items": items,
        "subtotal": subtotal,
        "bill_breakdown": bill_breakdown,
        "eta_minutes": eta_min,
        "travel_minutes": travel_min,
        "prep_minutes": max_prep,
        "delivery_address": profile.address,
        "warnings": warnings,
        "requires_budget_ack": requires_budget_ack,
        "requires_high_value_ack": requires_high_value_ack,
    }


def add_to_cart(
    db: Session,
    profile: Profile,
    dish_id: str,
    quantity: int = 1,
    *,
    replace_cart: bool = False,
    limits: SessionLimits | None = None,
) -> dict:
    if quantity < 1 or quantity > 50:
        raise ValueError("Quantity must be between 1 and 50.")

    dish = db.get(Dish, dish_id)
    if dish is None:
        raise LookupError(f"Dish not found: {dish_id}")
    restaurant = db.get(Restaurant, dish.restaurant_id)
    if restaurant is None:
        raise LookupError(f"Restaurant not found for dish: {dish_id}")

    # Mandatory guardrail check before any cart mutation.
    validate_dish_for_user(db, profile, restaurant, dish, limits=limits, now_utc=get_now())

    cart = get_or_create_cart(db, profile.user_id)
    existing_items = db.scalars(select(CartItem).where(CartItem.cart_id == cart.id)).all()

    if cart.restaurant_id is not None and cart.restaurant_id != restaurant.id:
        if not replace_cart:
            from app.safety import SafetyViolation

            raise SafetyViolation(
                code="DIFFERENT_RESTAURANT",
                message=(
                    f"Cart already contains items from {cart.restaurant_id}. "
                    "Pass replace_cart=true to start a new cart at this restaurant."
                ),
                http_status=409,
            )
        db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
        db.execute(delete(CartAddon).where(CartAddon.cart_id == cart.id))
        cart.restaurant_id = restaurant.id
        existing_items = []
    elif cart.restaurant_id is None:
        cart.restaurant_id = restaurant.id

    existing = next((i for i in existing_items if i.dish_id == dish.id), None)
    new_qty = (existing.quantity + quantity) if existing else quantity
    if new_qty > 50:
        raise ValueError("Total quantity per dish cannot exceed 50.")

    # Check explicit session max_total if set.
    addons_total = sum(
        a.unit_price * a.quantity for a in db.scalars(select(CartAddon).where(CartAddon.cart_id == cart.id)).all()
    )
    projected_total = (
        sum(i.unit_price * i.quantity for i in existing_items if i.dish_id != dish.id)
        + addons_total
        + dish.price * new_qty
    )
    evaluate_total_rules(profile, projected_total, limits=limits)

    if existing:
        existing.quantity = new_qty
        existing.unit_price = dish.price
    else:
        db.add(
            CartItem(
                cart_id=cart.id,
                dish_id=dish.id,
                quantity=quantity,
                unit_price=dish.price,
            )
        )

    db.commit()
    db.refresh(cart)
    return serialize_cart(db, profile, cart, limits=limits)


def update_cart_item_quantity(
    db: Session,
    profile: Profile,
    dish_id: str,
    quantity: int,
    *,
    limits: SessionLimits | None = None,
) -> dict:
    cart = get_or_create_cart(db, profile.user_id)
    item = db.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id)
    )
    if item is None:
        raise LookupError(f"Dish {dish_id} is not in your cart.")
    if quantity <= 0:
        db.delete(item)
        db.flush()
        remaining = db.scalars(select(CartItem).where(CartItem.cart_id == cart.id)).all()
        if not remaining:
            db.execute(delete(CartAddon).where(CartAddon.cart_id == cart.id))
            cart.restaurant_id = None
        db.commit()
        return serialize_cart(db, profile, cart, limits=limits)
    if quantity > 50:
        raise ValueError("Quantity must be between 1 and 50.")

    dish = db.get(Dish, dish_id)
    restaurant = db.get(Restaurant, dish.restaurant_id) if dish else None
    if dish is None or restaurant is None:
        raise LookupError(f"Dish not found: {dish_id}")
    validate_dish_for_user(db, profile, restaurant, dish, limits=limits, now_utc=get_now())

    others_total = sum(
        i.unit_price * i.quantity
        for i in db.scalars(select(CartItem).where(CartItem.cart_id == cart.id)).all()
        if i.dish_id != dish_id
    )
    evaluate_total_rules(profile, others_total + dish.price * quantity, limits=limits)
    item.quantity = quantity
    item.unit_price = dish.price
    db.commit()
    return serialize_cart(db, profile, cart, limits=limits)


def remove_from_cart(
    db: Session,
    profile: Profile,
    dish_id: str,
    *,
    limits: SessionLimits | None = None,
) -> dict:
    return update_cart_item_quantity(db, profile, dish_id, 0, limits=limits)


def clear_cart(db: Session, profile: Profile) -> dict:
    cart = get_or_create_cart(db, profile.user_id)
    db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    db.execute(delete(CartAddon).where(CartAddon.cart_id == cart.id))
    cart.restaurant_id = None
    db.commit()
    return serialize_cart(db, profile, cart)


def add_addon_to_cart(
    db: Session,
    profile: Profile,
    addon_id: str,
    quantity: int = 1,
    *,
    limits: SessionLimits | None = None,
) -> dict:
    if quantity < 1 or quantity > 20:
        raise ValueError("Addon quantity must be between 1 and 20.")
    cart = get_or_create_cart(db, profile.user_id)
    if cart.restaurant_id is None:
        raise SafetyViolation(code="EMPTY_CART", message="Add a main dish before adding extras.")
    addon = db.get(DishAddon, addon_id)
    if addon is None:
        raise LookupError(f"Add-on not found: {addon_id}")
    validate_addon_for_user(profile, addon, limits=limits)

    existing_addons = db.scalars(select(CartAddon).where(CartAddon.cart_id == cart.id)).all()
    existing = next((a for a in existing_addons if a.addon_id == addon.id), None)
    new_qty = (existing.quantity + quantity) if existing else quantity
    if new_qty > 20:
        raise ValueError("Total quantity per add-on cannot exceed 20.")

    dishes_total = sum(
        i.unit_price * i.quantity for i in db.scalars(select(CartItem).where(CartItem.cart_id == cart.id)).all()
    )
    other_addons_total = sum(a.unit_price * a.quantity for a in existing_addons if a.addon_id != addon.id)
    evaluate_total_rules(profile, dishes_total + other_addons_total + addon.price * new_qty, limits=limits)

    if existing:
        existing.quantity = new_qty
        existing.unit_price = addon.price
    else:
        db.add(CartAddon(cart_id=cart.id, addon_id=addon.id, quantity=quantity, unit_price=addon.price))
    db.commit()
    db.refresh(cart)
    return serialize_cart(db, profile, cart, limits=limits)


def update_addon_quantity(
    db: Session,
    profile: Profile,
    addon_id: str,
    quantity: int,
    *,
    limits: SessionLimits | None = None,
) -> dict:
    cart = get_or_create_cart(db, profile.user_id)
    row = db.scalar(select(CartAddon).where(CartAddon.cart_id == cart.id, CartAddon.addon_id == addon_id))
    if row is None:
        raise LookupError(f"Add-on {addon_id} is not in your cart.")
    if quantity <= 0:
        db.delete(row)
        db.commit()
        return serialize_cart(db, profile, cart, limits=limits)
    if quantity > 20:
        raise ValueError("Addon quantity must be between 1 and 20.")
    addon = db.get(DishAddon, addon_id)
    if addon is None:
        raise LookupError(f"Add-on not found: {addon_id}")
    validate_addon_for_user(profile, addon, limits=limits)

    dishes_total = sum(
        i.unit_price * i.quantity for i in db.scalars(select(CartItem).where(CartItem.cart_id == cart.id)).all()
    )
    other_addons = sum(
        a.unit_price * a.quantity
        for a in db.scalars(select(CartAddon).where(CartAddon.cart_id == cart.id)).all()
        if a.addon_id != addon_id
    )
    evaluate_total_rules(profile, dishes_total + other_addons + addon.price * quantity, limits=limits)
    row.quantity = quantity
    row.unit_price = addon.price
    db.commit()
    return serialize_cart(db, profile, cart, limits=limits)
