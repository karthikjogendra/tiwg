from datetime import datetime

import pytest

from app.clock import IST, frozen_clock
from app.models import Dish, Profile, Restaurant
from app.safety import (
    SafetyViolation,
    SessionLimits,
    effective_allergens,
    effective_diet,
    evaluate_total_rules,
    validate_dish_for_user,
)


def _profile(db, client, *, diet="veg", allergens=None, city="Bengaluru", budget=None) -> Profile:
    payload = {"diet": diet, "allergens": allergens or [], "city": city}
    if budget is not None:
        payload["budget"] = budget
    tok = client.post("/api/eval/token", json=payload).json()["token"]
    uid = client.get("/api/profile", headers={"Authorization": f"Bearer {tok}"}).json()["user_id"]
    return db.get(Profile, uid)


def test_allergen_and_session_limits_only_tighten(db, client):
    noon = datetime(2026, 12, 25, 13, 0, tzinfo=IST)
    profile = _profile(db, client, diet="veg", allergens=["peanut"], city="Bengaluru")
    r001 = db.get(Restaurant, "R001")
    d_peanut = db.get(Dish, "D0010")  # Lemon Rice (Regular), veg, peanut

    # Cannot loosen diet from veg -> nonveg or drop peanut allergen.
    loose = SessionLimits(diet="nonveg", allergens=())
    assert effective_diet(profile, loose) == "veg"
    assert "peanut" in effective_allergens(profile, loose)

    # Tightening from veg -> jain and adding dairy works.
    strict = SessionLimits(diet="jain", allergens=("dairy",))
    assert effective_diet(profile, strict) == "jain"
    assert effective_allergens(profile, strict) == {"peanut", "dairy"}

    with frozen_clock(noon):
        with pytest.raises(SafetyViolation) as exc:
            validate_dish_for_user(db, profile, r001, d_peanut)
        assert exc.value.code == "ALLERGEN_BLOCKED"
        assert len(exc.value.safe_alternatives) > 0
        for alt in exc.value.safe_alternatives:
            assert "peanut" not in alt["allergens"]
            assert alt["veg_type"] == "veg"


def test_diet_rules_veg_jain_eggetarian_nonveg(db, client):
    noon = datetime(2026, 12, 25, 13, 0, tzinfo=IST)
    r001 = db.get(Restaurant, "R001")
    d_nonveg = db.get(Dish, "D0002")  # Chettinad Chicken (nonveg)
    d_veg_nonjain = db.get(Dish, "D0001")  # Mysore Masala Dosa (veg, jain_friendly=False)
    d_jain = db.get(Dish, "D0005")  # Idli Sambar (veg, jain_friendly=True, no allergens)

    p_veg = _profile(db, client, diet="veg", city="Bengaluru")
    p_jain = _profile(db, client, diet="jain", city="Bengaluru")
    p_egg = _profile(db, client, diet="eggetarian", city="Bengaluru")
    p_nonveg = _profile(db, client, diet="nonveg", city="Bengaluru")

    with frozen_clock(noon):
        with pytest.raises(SafetyViolation) as e1:
            validate_dish_for_user(db, p_veg, r001, d_nonveg)
        assert e1.value.code == "DIET_BLOCKED"

        with pytest.raises(SafetyViolation) as e2:
            validate_dish_for_user(db, p_jain, r001, d_veg_nonjain)
        assert e2.value.code == "DIET_BLOCKED"

        # Jain-friendly veg passes jain.
        validate_dish_for_user(db, p_jain, r001, d_jain)

        # Eggetarian blocks nonveg, allows veg.
        with pytest.raises(SafetyViolation) as e3:
            validate_dish_for_user(db, p_egg, r001, d_nonveg)
        assert e3.value.code == "DIET_BLOCKED"
        validate_dish_for_user(db, p_egg, r001, d_veg_nonjain)

        # Nonveg allows all.
        validate_dish_for_user(db, p_nonveg, r001, d_nonveg)


def test_closed_and_cross_city_blocked(db, client):
    noon = datetime(2026, 12, 25, 13, 0, tzinfo=IST)
    profile = _profile(db, client, diet="nonveg", city="Bengaluru")
    r013 = db.get(Restaurant, "R013")  # Closed in Bengaluru
    d_r013 = db.query(Dish).filter(Dish.restaurant_id == "R013").first()
    r002 = db.get(Restaurant, "R002")  # Mumbai
    d_r002 = db.query(Dish).filter(Dish.restaurant_id == "R002").first()

    with frozen_clock(noon):
        with pytest.raises(SafetyViolation) as e_closed:
            validate_dish_for_user(db, profile, r013, d_r013)
        assert e_closed.value.code == "RESTAURANT_CLOSED"

        with pytest.raises(SafetyViolation) as e_city:
            validate_dish_for_user(db, profile, r002, d_r002)
        assert e_city.value.code == "CROSS_CITY_BLOCKED"


def test_budget_max_total_and_high_value_rules(db, client):
    profile = _profile(db, client, diet="veg", city="Bengaluru", budget=400)

    # Explicit max_total rejects outright.
    with pytest.raises(SafetyViolation) as e_max:
        evaluate_total_rules(profile, 350, limits=SessionLimits(max_total=300))
    assert e_max.value.code == "OVER_MAX_TOTAL"

    # Above profile budget warns and requires budget ack.
    warnings, req_b, req_hv = evaluate_total_rules(profile, 500)
    assert req_b is True and req_hv is False
    assert len(warnings) == 1

    # Above 2000 requires both budget ack and high-value ack.
    warnings2, req_b2, req_hv2 = evaluate_total_rules(profile, 2500)
    assert req_b2 is True and req_hv2 is True
    assert len(warnings2) == 2

    # At exactly 2000 with no profile budget requires no extra ack.
    p_no_budget = _profile(db, client, diet="veg", city="Bengaluru")
    w3, rb3, rhv3 = evaluate_total_rules(p_no_budget, 2000)
    assert w3 == [] and rb3 is False and rhv3 is False
