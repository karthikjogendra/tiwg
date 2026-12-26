"""Order preview, confirmation-gated placement, status simulator, and cancellation."""

import hashlib
import json
import secrets
from datetime import datetime, timedelta, UTC
from uuid import uuid4

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.clock import IST, get_now
from app.config import settings
from app.models import (
    Cart,
    CartAddon,
    CartItem,
    Dish,
    DishAddon,
    Order,
    OrderCoOccurrence,
    OrderEvent,
    Preview,
    Profile,
    Restaurant,
)
from app.safety import (
    SafetyViolation,
    SessionLimits,
    evaluate_total_rules,
    validate_addon_for_user,
    validate_dish_for_user,
)
from app.services.catalog import cart_eta_minutes, haversine_km
from app.services.pricing import compute_bill_breakdown

PREVIEW_TTL_MINUTES = 5
LIFECYCLE_STAGES = [
    (0, "PLACED", "Order placed successfully"),
    (30, "ACCEPTED", "Restaurant accepted your order"),
    (90, "PREPARING", "Kitchen is preparing your food"),
    (240, "OUT_FOR_DELIVERY", "Delivery partner is on the way"),
    (420, "DELIVERED", "Order delivered"),
]
CANCELLABLE_STATUSES = {"PLACED", "ACCEPTED"}


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _compute_cart_hash(restaurant_id: str, address: str, items: list[tuple[str, int, int]]) -> str:
    payload = {
        "restaurant_id": restaurant_id,
        "address": address,
        "items": sorted([list(i) for i in items]),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _load_validated_cart_state(
    db: Session,
    profile: Profile,
    *,
    limits: SessionLimits | None = None,
    now_utc: datetime | None = None,
) -> tuple[Cart, Restaurant, list[dict], int, int, str, list[str], bool, bool]:
    now = now_utc or get_now()
    cart = db.scalar(select(Cart).where(Cart.user_id == profile.user_id))
    if cart is None or cart.restaurant_id is None:
        raise SafetyViolation(code="EMPTY_CART", message="Your cart is empty.")

    item_rows = db.scalars(
        select(CartItem).where(CartItem.cart_id == cart.id).order_by(CartItem.id)
    ).all()
    if not item_rows:
        raise SafetyViolation(code="EMPTY_CART", message="Your cart is empty.")

    restaurant = db.get(Restaurant, cart.restaurant_id)
    if restaurant is None:
        raise SafetyViolation(code="RESTAURANT_NOT_FOUND", message="Restaurant no longer exists.")

    items_out: list[dict] = []
    hash_tuples: list[tuple[str, int, int]] = []
    prep_times: list[int] = []
    total = 0

    for row in item_rows:
        dish = db.get(Dish, row.dish_id)
        if dish is None:
            raise SafetyViolation(code="DISH_NOT_FOUND", message=f"Dish {row.dish_id} no longer exists.")
        validate_dish_for_user(db, profile, restaurant, dish, limits=limits, now_utc=now)
        line_total = dish.price * row.quantity
        total += line_total
        prep_times.append(dish.prep_minutes)
        hash_tuples.append((dish.id, row.quantity, dish.price))
        items_out.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "quantity": row.quantity,
                "unit_price": dish.price,
                "line_total": line_total,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "spice_level": dish.spice_level,
                "allergens": list(dish.allergens or []),
                "prep_minutes": dish.prep_minutes,
            }
        )

    addon_rows = db.scalars(
        select(CartAddon).where(CartAddon.cart_id == cart.id).order_by(CartAddon.id)
    ).all()
    for row in addon_rows:
        addon = db.get(DishAddon, row.addon_id)
        if addon is None:
            raise SafetyViolation(code="DISH_NOT_FOUND", message=f"Add-on {row.addon_id} no longer exists.")
        validate_addon_for_user(profile, addon, limits=limits)
        line_total = addon.price * row.quantity
        total += line_total
        prep_times.append(addon.prep_minutes)
        hash_tuples.append((addon.id, row.quantity, addon.price))
        items_out.append(
            {
                "dish_id": addon.id,
                "item_type": "addon",
                "name": addon.name,
                "quantity": row.quantity,
                "unit_price": addon.price,
                "line_total": line_total,
                "veg_type": addon.veg_type,
                "jain_friendly": addon.jain_friendly,
                "spice_level": addon.spice_level,
                "allergens": list(addon.allergens or []),
                "prep_minutes": addon.prep_minutes,
            }
        )

    warnings, req_budget, req_high_value = evaluate_total_rules(profile, total, limits=limits)
    dist = haversine_km(profile.lat, profile.lng, float(restaurant.lat), float(restaurant.lng))
    eta = cart_eta_minutes(prep_times, dist) or 0
    cart_hash = _compute_cart_hash(restaurant.id, profile.address, hash_tuples)
    return cart, restaurant, items_out, total, eta, cart_hash, warnings, req_budget, req_high_value


def preview_order(
    db: Session,
    profile: Profile,
    *,
    limits: SessionLimits | None = None,
    now_utc: datetime | None = None,
) -> dict:
    now = now_utc or get_now()
    cart, restaurant, items, total, eta, cart_hash, warnings, req_budget, req_high_value = (
        _load_validated_cart_state(db, profile, limits=limits, now_utc=now)
    )
    conf_id = secrets.token_urlsafe(24)
    expires_at = now + timedelta(minutes=PREVIEW_TTL_MINUTES)

    preview = Preview(
        confirmation_id=conf_id,
        user_id=profile.user_id,
        restaurant_id=restaurant.id,
        cart_hash=cart_hash,
        total=total,
        eta_minutes=eta,
        warnings=warnings,
        requires_budget_ack=req_budget,
        requires_high_value_ack=req_high_value,
        created_at=now,
        expires_at=expires_at,
    )
    db.add(preview)
    db.commit()
    dist = haversine_km(profile.lat, profile.lng, float(restaurant.lat), float(restaurant.lng))
    bill_breakdown = compute_bill_breakdown(total, dist)
    return {
        "confirmation_id": conf_id,
        "restaurant_id": restaurant.id,
        "restaurant_name": restaurant.name,
        "items": items,
        "total": total,
        "bill_breakdown": bill_breakdown,
        "eta_minutes": eta,
        "delivery_address": profile.address,
        "warnings": warnings,
        "requires_budget_ack": req_budget,
        "requires_high_value_ack": req_high_value,
        "expires_at": expires_at.isoformat(),
    }


def _hour_bucket(now_utc: datetime) -> str:
    hr = _ensure_utc(now_utc).astimezone(IST).hour
    if hr >= 22 or hr < 3:
        return "late_night"
    if 11 <= hr < 16:
        return "lunch"
    if 18 <= hr < 22:
        return "dinner"
    return "other"


def _record_co_occurrences(db: Session, restaurant_id: str, items: list[dict], now_utc: datetime) -> None:
    bucket = _hour_bucket(now_utc)
    dishes = [it for it in items if it.get("item_type", "dish") == "dish"]
    if not dishes:
        return
    pairs: list[tuple[str, str, str]] = []
    for d in dishes:
        for other in items:
            if other["dish_id"] == d["dish_id"]:
                continue
            pairs.append((d["dish_id"], other["dish_id"], other.get("item_type", "dish")))
    for dish_id, paired_id, paired_type in pairs:
        row = db.scalar(
            select(OrderCoOccurrence).where(
                OrderCoOccurrence.restaurant_id == restaurant_id,
                OrderCoOccurrence.dish_id == dish_id,
                OrderCoOccurrence.paired_id == paired_id,
                OrderCoOccurrence.paired_type == paired_type,
                OrderCoOccurrence.hour_bucket == bucket,
            )
        )
        if row is None:
            db.add(
                OrderCoOccurrence(
                    restaurant_id=restaurant_id,
                    dish_id=dish_id,
                    paired_id=paired_id,
                    paired_type=paired_type,
                    hour_bucket=bucket,
                    count=1,
                )
            )
        else:
            row.count += 1


def place_order(
    db: Session,
    profile: Profile,
    confirmation_id: str | None,
    *,
    acknowledge_over_budget: bool = False,
    acknowledge_high_value: bool = False,
    idempotency_key: str | None = None,
    limits: SessionLimits | None = None,
    now_utc: datetime | None = None,
) -> dict:
    now = now_utc or get_now()
    if idempotency_key and idempotency_key.strip():
        existing_order = db.scalar(
            select(Order).where(
                Order.user_id == profile.user_id,
                Order.idempotency_key == idempotency_key.strip(),
            )
        )
        if existing_order is not None:
            return track_order(db, profile.user_id, existing_order.id, now_utc=now)
    if not confirmation_id or not confirmation_id.strip():
        raise SafetyViolation(
            code="CONFIRMATION_REQUIRED",
            message="A valid confirmation_id from preview_order is required before placing an order.",
            http_status=400,
        )

    preview = db.get(Preview, confirmation_id.strip())
    if preview is None:
        raise SafetyViolation(
            code="CONFIRMATION_INVALID",
            message="Unknown confirmation_id. Call preview_order first.",
            http_status=400,
        )
    if preview.user_id != profile.user_id:
        raise SafetyViolation(
            code="CONFIRMATION_WRONG_USER",
            message="This confirmation_id does not belong to your account.",
            http_status=403,
        )
    if preview.used_at is not None:
        raise SafetyViolation(
            code="CONFIRMATION_USED",
            message="This confirmation_id has already been used.",
            http_status=409,
        )
    if now >= _ensure_utc(preview.expires_at):
        raise SafetyViolation(
            code="CONFIRMATION_EXPIRED",
            message="This confirmation_id has expired. Call preview_order again.",
            http_status=400,
        )

    # Re-run full safety.py validation inside place_order (closed, city, diet, allergen, budget, high value).
    cart, restaurant, items, total, eta, cart_hash, _warnings, req_budget, req_high_value = (
        _load_validated_cart_state(db, profile, limits=limits, now_utc=now)
    )
    if cart_hash != preview.cart_hash or total != preview.total or restaurant.id != preview.restaurant_id:
        raise SafetyViolation(
            code="CART_CHANGED",
            message="Your cart or address changed after preview_order. Please preview again.",
            http_status=409,
        )
    if req_budget and not acknowledge_over_budget:
        raise SafetyViolation(
            code="BUDGET_ACK_REQUIRED",
            message=(
                f"Order total ₹{total} exceeds your profile budget of ₹{profile.default_budget}. "
                "Explicit acknowledgement is required."
            ),
            http_status=400,
        )
    if req_high_value and not acknowledge_high_value:
        raise SafetyViolation(
            code="HIGH_VALUE_ACK_REQUIRED",
            message=(
                f"Order total ₹{total} exceeds ₹2,000. "
                "A second explicit high-value acknowledgement is required."
            ),
            http_status=400,
        )

    # Atomic single-use claim prevents double submission races.
    order_id = f"ORD-{uuid4().hex[:10].upper()}"
    claim = db.execute(
        update(Preview)
        .where(Preview.confirmation_id == preview.confirmation_id, Preview.used_at.is_(None))
        .values(used_at=now, order_id=order_id)
    )
    if claim.rowcount != 1:
        db.rollback()
        raise SafetyViolation(
            code="CONFIRMATION_USED",
            message="This confirmation_id has already been used.",
            http_status=409,
        )

    order = Order(
        id=order_id,
        user_id=profile.user_id,
        restaurant_id=restaurant.id,
        confirmation_id=preview.confirmation_id,
        idempotency_key=(idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None),
        items=items,
        total=total,
        eta_minutes=eta,
        delivery_address=profile.address,
        status="PLACED",
        placed_at=now,
    )
    db.add(order)
    db.add(OrderEvent(order_id=order_id, status="PLACED", note="Order placed", created_at=now))
    _record_co_occurrences(db, restaurant.id, items, now)

    # Clear cart atomically.
    db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    db.execute(delete(CartAddon).where(CartAddon.cart_id == cart.id))
    cart.restaurant_id = None
    db.commit()

    return {
        "order_id": order.id,
        "restaurant_id": restaurant.id,
        "restaurant_name": restaurant.name,
        "status": order.status,
        "items": order.items,
        "total": order.total,
        "eta_minutes": order.eta_minutes,
        "delivery_address": order.delivery_address,
        "placed_at": _ensure_utc(order.placed_at).isoformat(),
    }


def advance_order_status(db: Session, order: Order, now_utc: datetime | None = None) -> Order:
    """Advance order lifecycle based on elapsed wall time * ORDER_SIM_SPEED."""
    if order.status in ("CANCELLED", "DELIVERED"):
        return order
    now = now_utc or get_now()
    placed = _ensure_utc(order.placed_at)
    sim_seconds = max(0.0, (now - placed).total_seconds()) * max(settings.order_sim_speed, 0.001)

    existing_statuses = {
        ev.status
        for ev in db.scalars(select(OrderEvent).where(OrderEvent.order_id == order.id)).all()
    }
    latest_status = order.status
    changed = False
    for threshold_sec, stage, note in LIFECYCLE_STAGES:
        if sim_seconds >= threshold_sec:
            if stage not in existing_statuses:
                db.add(
                    OrderEvent(
                        order_id=order.id,
                        status=stage,
                        note=note,
                        created_at=placed + timedelta(seconds=threshold_sec / max(settings.order_sim_speed, 0.001)),
                    )
                )
                changed = True
            latest_status = stage

    if latest_status != order.status:
        order.status = latest_status
        changed = True
    if changed:
        db.commit()
        db.refresh(order)
    return order


def _serialize_order(db: Session, order: Order) -> dict:
    rest = db.execute(select(Restaurant.name).where(Restaurant.id == order.restaurant_id)).first()
    events = db.scalars(
        select(OrderEvent).where(OrderEvent.order_id == order.id).order_by(OrderEvent.created_at, OrderEvent.id)
    ).all()
    return {
        "order_id": order.id,
        "restaurant_id": order.restaurant_id,
        "restaurant_name": rest[0] if rest else order.restaurant_id,
        "status": order.status,
        "items": order.items,
        "total": order.total,
        "eta_minutes": order.eta_minutes,
        "delivery_address": order.delivery_address,
        "placed_at": _ensure_utc(order.placed_at).isoformat(),
        "cancelled_at": _ensure_utc(order.cancelled_at).isoformat() if order.cancelled_at else None,
        "events": [
            {
                "status": ev.status,
                "note": ev.note,
                "created_at": _ensure_utc(ev.created_at).isoformat(),
            }
            for ev in events
        ],
    }


def list_orders(db: Session, user_id: str, now_utc: datetime | None = None) -> list[dict]:
    orders = db.scalars(
        select(Order).where(Order.user_id == user_id).order_by(Order.placed_at.desc())
    ).all()
    return [_serialize_order(db, advance_order_status(db, o, now_utc)) for o in orders]


def track_order(db: Session, user_id: str, order_id: str, now_utc: datetime | None = None) -> dict:
    order = db.get(Order, order_id)
    if order is None or order.user_id != user_id:
        raise LookupError(f"Order not found: {order_id}")
    order = advance_order_status(db, order, now_utc)
    return _serialize_order(db, order)


def cancel_order(
    db: Session,
    user_id: str,
    order_id: str,
    reason: str | None = None,
    now_utc: datetime | None = None,
) -> dict:
    now = now_utc or get_now()
    order = db.get(Order, order_id)
    if order is None or order.user_id != user_id:
        raise LookupError(f"Order not found: {order_id}")
    order = advance_order_status(db, order, now)
    if order.status not in CANCELLABLE_STATUSES:
        raise SafetyViolation(
            code="CANCEL_NOT_ALLOWED",
            message=f"Order cannot be cancelled while in status {order.status}. Allowed only in PLACED or ACCEPTED.",
            http_status=409,
        )
    order.status = "CANCELLED"
    order.cancelled_at = now
    db.add(
        OrderEvent(
            order_id=order.id,
            status="CANCELLED",
            note=(reason or "Cancelled by user").strip() or "Cancelled by user",
            created_at=now,
        )
    )
    db.commit()
    return _serialize_order(db, order)
