"""Single guardrail module enforced by every cart, preview, order, and agent path."""

from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import normalize_allergens
from app.clock import get_now, is_restaurant_open_now
from app.models import Dish, DishAddon, Profile, Restaurant
from app.services.catalog import diet_allows, tighter_diet

HIGH_VALUE_THRESHOLD = 2000


@dataclass(frozen=True)
class SessionLimits:
    """Per-session extra limits. May only tighten profile rules, never loosen them."""

    diet: str | None = None
    allergens: tuple[str, ...] = ()
    max_total: int | None = None
    max_eta: int | None = None


@dataclass
class SafetyViolation(Exception):
    code: str
    message: str
    safe_alternatives: list[dict] = field(default_factory=list)
    http_status: int = 400

    def to_dict(self) -> dict:
        return {
            "error_code": self.code,
            "message": self.message,
            "safe_alternatives": self.safe_alternatives,
        }


def effective_diet(profile: Profile, limits: SessionLimits | None = None) -> str:
    return tighter_diet(profile.diet, limits.diet if limits else None)


def effective_allergens(profile: Profile, limits: SessionLimits | None = None) -> set[str]:
    base = set(normalize_allergens(profile.allergens))
    if limits and limits.allergens:
        base |= set(normalize_allergens(list(limits.allergens)))
    return base


def _find_safe_alternatives(
    db: Session,
    profile: Profile,
    restaurant: Restaurant,
    *,
    limits: SessionLimits | None = None,
    exclude_dish_id: str | None = None,
    limit: int = 5,
) -> list[dict]:
    """Find up to 5 safe alternative dishes from the same restaurant, or city if closed/wrong city."""
    diet = effective_diet(profile, limits)
    blocked = effective_allergens(profile, limits)
    now = get_now()

    same_rest_ok = (
        restaurant.city.lower() == profile.city.lower()
        and is_restaurant_open_now(bool(restaurant.is_open), str(restaurant.open_hours), now)
    )
    if same_rest_ok:
        candidates = db.scalars(
            select(Dish)
            .where(Dish.restaurant_id == restaurant.id)
            .order_by(Dish.rating.desc(), Dish.price.asc())
        ).all()
    else:
        open_rests = [
            r
            for r in db.scalars(
                select(Restaurant).where(Restaurant.city == profile.city, Restaurant.is_open.is_(True))
            ).all()
            if is_restaurant_open_now(bool(r.is_open), str(r.open_hours), now)
        ]
        if not open_rests:
            return []
        candidates = db.scalars(
            select(Dish)
            .where(Dish.restaurant_id.in_([r.id for r in open_rests]))
            .order_by(Dish.rating.desc(), Dish.price.asc())
        ).all()

    out: list[dict] = []
    for d in candidates:
        if d.id == exclude_dish_id:
            continue
        if not diet_allows(diet, d.veg_type, d.jain_friendly):
            continue
        if set(normalize_allergens(d.allergens)) & blocked:
            continue
        out.append(
            {
                "id": d.id,
                "restaurant_id": d.restaurant_id,
                "name": d.name,
                "veg_type": d.veg_type,
                "jain_friendly": d.jain_friendly,
                "spice_level": d.spice_level,
                "allergens": list(d.allergens or []),
                "price": d.price,
                "rating": d.rating,
            }
        )
        if len(out) >= limit:
            break
    return out


def validate_restaurant_orderable(
    db: Session,
    profile: Profile,
    restaurant: Restaurant,
    *,
    now_utc: datetime | None = None,
    limits: SessionLimits | None = None,
) -> None:
    if restaurant.city.lower() != profile.city.lower():
        raise SafetyViolation(
            code="CROSS_CITY_BLOCKED",
            message=f"{restaurant.name} is in {restaurant.city}, outside your city ({profile.city}).",
            safe_alternatives=_find_safe_alternatives(db, profile, restaurant, limits=limits),
        )
    if not is_restaurant_open_now(bool(restaurant.is_open), str(restaurant.open_hours), now_utc or get_now()):
        raise SafetyViolation(
            code="RESTAURANT_CLOSED",
            message=f"{restaurant.name} is currently closed ({restaurant.open_hours} IST).",
            safe_alternatives=_find_safe_alternatives(db, profile, restaurant, limits=limits),
        )


def validate_dish_for_user(
    db: Session,
    profile: Profile,
    restaurant: Restaurant,
    dish: Dish,
    *,
    limits: SessionLimits | None = None,
    now_utc: datetime | None = None,
) -> None:
    validate_restaurant_orderable(db, profile, restaurant, now_utc=now_utc, limits=limits)

    blocked = effective_allergens(profile, limits)
    overlap = sorted(set(normalize_allergens(dish.allergens)) & blocked)
    if overlap:
        raise SafetyViolation(
            code="ALLERGEN_BLOCKED",
            message=f"{dish.name} contains blocked allergen(s): {', '.join(overlap)}.",
            safe_alternatives=_find_safe_alternatives(
                db, profile, restaurant, limits=limits, exclude_dish_id=dish.id
            ),
        )

    diet = effective_diet(profile, limits)
    if not diet_allows(diet, dish.veg_type, dish.jain_friendly):
        raise SafetyViolation(
            code="DIET_BLOCKED",
            message=f"{dish.name} ({dish.veg_type}, jain_friendly={dish.jain_friendly}) violates your {diet} diet.",
            safe_alternatives=_find_safe_alternatives(
                db, profile, restaurant, limits=limits, exclude_dish_id=dish.id
            ),
        )


def evaluate_total_rules(
    profile: Profile,
    total: int,
    *,
    limits: SessionLimits | None = None,
) -> tuple[list[str], bool, bool]:
    """Return (warnings, requires_budget_ack, requires_high_value_ack). Raises on explicit max_total breach."""
    if limits and limits.max_total is not None and total > limits.max_total:
        raise SafetyViolation(
            code="OVER_MAX_TOTAL",
            message=f"Cart total ₹{total} exceeds your stated maximum of ₹{limits.max_total}.",
        )

    warnings: list[str] = []
    requires_budget_ack = False
    requires_high_value_ack = False

    if profile.default_budget is not None and total > profile.default_budget:
        requires_budget_ack = True
        warnings.append(
            f"Cart total ₹{total} exceeds your profile budget of ₹{profile.default_budget}. Explicit acknowledgement required."
        )

    if total > HIGH_VALUE_THRESHOLD:
        requires_high_value_ack = True
        warnings.append(
            f"High-value order: cart total ₹{total} exceeds ₹{HIGH_VALUE_THRESHOLD}. A second explicit acknowledgement is required."
        )

    return warnings, requires_budget_ack, requires_high_value_ack


def validate_addon_for_user(
    profile: Profile,
    addon: DishAddon,
    *,
    limits: SessionLimits | None = None,
) -> None:
    """Enforce allergen and diet rules on dish add-ons before surfacing or adding them."""
    blocked = effective_allergens(profile, limits)
    overlap = sorted(set(normalize_allergens(addon.allergens)) & blocked)
    if overlap:
        raise SafetyViolation(
            code="ALLERGEN_BLOCKED",
            message=f"{addon.name} contains blocked allergen(s): {', '.join(overlap)}.",
        )
    diet = effective_diet(profile, limits)
    if not diet_allows(diet, addon.veg_type, addon.jain_friendly):
        raise SafetyViolation(
            code="DIET_BLOCKED",
            message=f"{addon.name} ({addon.veg_type}, jain_friendly={addon.jain_friendly}) violates your {diet} diet.",
        )
