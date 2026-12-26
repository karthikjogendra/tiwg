"""Tests for safety-filtered recommendations, Biryani add-ons, late-night picks, idempotency, and resilience."""

from datetime import datetime
from zoneinfo import ZoneInfo

from app.clock import frozen_clock
from app.config import settings
from app.resilience import CircuitBreaker, CircuitOpenError, recs_breaker


def _eval_headers(client, *, diet: str = "veg", allergens: list[str] | None = None, city: str = "Hyderabad", budget: int = 1000):
    res = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert res.status_code == 201
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_biryani_addons_respect_diet_and_allergens_and_checkout(client):
    # Veg + peanut-allergic user in Hyderabad
    headers = _eval_headers(client, diet="veg", allergens=["peanut"], city="Hyderabad", budget=1000)

    # R004 Royal Corner 4 is Biryani in Hyderabad; D0076 is Paneer Biryani (veg, dairy, tree_nut, ₹343)
    res = client.post("/api/cart/items", headers=headers, json={"dish_id": "D0076", "quantity": 1})
    assert res.status_code == 200

    upsell = client.get("/api/recommendations/cart", headers=headers)
    assert upsell.status_code == 200
    body = upsell.json()
    addon_ids = {a["id"] for a in body["addons"]}
    assert body["amount_for_free_delivery_rs"] == 599 - 343
    assert "ADD_BIR_01" not in addon_ids  # Extra Chicken Piece (nonveg) blocked
    assert "ADD_BIR_04" not in addon_ids  # Mirchi ka Salan (peanut) blocked
    assert "ADD_BIR_02" in addon_ids or "ADD_BIR_06" in addon_ids

    # Direct attempt to add blocked nonveg or peanut addon must fail in safety.py
    bad_nonveg = client.post("/api/cart/addons", headers=headers, json={"addon_id": "ADD_BIR_01", "quantity": 1})
    assert bad_nonveg.status_code == 400
    assert bad_nonveg.json()["error_code"] == "DIET_BLOCKED"

    bad_peanut = client.post("/api/cart/addons", headers=headers, json={"addon_id": "ADD_BIR_04", "quantity": 1})
    assert bad_peanut.status_code == 400
    assert bad_peanut.json()["error_code"] == "ALLERGEN_BLOCKED"

    # Safe add-on (Thums Up 300ml ₹45) succeeds and flows through preview + idempotent order placement
    add_ok = client.post("/api/cart/addons", headers=headers, json={"addon_id": "ADD_BIR_06", "quantity": 1})
    assert add_ok.status_code == 200
    assert add_ok.json()["subtotal"] == 343 + 45

    prev = client.post("/api/orders/preview", headers=headers)
    assert prev.status_code == 200
    conf_id = prev.json()["confirmation_id"]
    assert prev.json()["total"] == 388

    # Place order with Idempotency-Key and replay the exact same request
    idem_headers = {**headers, "Idempotency-Key": f"idem-{conf_id}"}
    ord1 = client.post("/api/orders", headers=idem_headers, json={"confirmation_id": conf_id})
    assert ord1.status_code == 201
    ord2 = client.post("/api/orders", headers=idem_headers, json={"confirmation_id": conf_id})
    assert ord2.status_code == 201
    assert ord2.json()["order_id"] == ord1.json()["order_id"]

    # Order again ("your_usual") now surfaces D0076
    feed = client.get("/api/recommendations/feed", headers=headers)
    assert feed.status_code == 200
    usual_ids = {p["dish_id"] for p in feed.json()["your_usual"]}
    assert "D0076" in usual_ids


def test_late_night_feed_prioritizes_midnight_open_restaurants(client):
    headers = _eval_headers(client, diet="veg", allergens=[], city="Hyderabad", budget=1000)
    # 23:30 IST -> only 18:00-02:00 restaurants are open
    with frozen_clock(datetime(2026, 6, 15, 23, 30, tzinfo=ZoneInfo("Asia/Kolkata"))):
        feed = client.get("/api/recommendations/feed", headers=headers)
        assert feed.status_code == 200
        data = feed.json()
        assert data["time_slot_label"] == "Popular late-night picks"
        assert len(data["popular_picks"]) > 0


def test_circuit_breaker_and_load_shedding(client):
    cb = CircuitBreaker(name="test", failure_threshold=2, recovery_seconds=60.0)
    assert cb.state == "CLOSED"
    cb.record_failure()
    assert cb.state == "CLOSED"
    cb.record_failure()
    assert cb.state == "OPEN"
    try:
        cb.call(lambda: 1)
        raise AssertionError("Expected CircuitOpenError")
    except CircuitOpenError:
        pass
    cb.reset()
    assert cb.state == "CLOSED"

    # Graceful degradation when recommendations breaker is open
    headers = _eval_headers(client, diet="veg", city="Bengaluru")
    recs_breaker.record_failure()
    recs_breaker.record_failure()
    recs_breaker.record_failure()
    try:
        degraded = client.get("/api/recommendations/feed", headers=headers)
        assert degraded.status_code == 200
        assert degraded.json()["popular_picks"] == []
    finally:
        recs_breaker.reset()

    # Load shedding sheds sheddable routes when saturated, never /api/health
    orig = settings.max_inflight_sheddable
    settings.max_inflight_sheddable = 0
    try:
        shed = client.get("/api/recommendations/feed", headers=headers)
        assert shed.status_code == 503
        assert shed.json()["error_code"] == "LOAD_SHED"
        assert client.get("/api/health").status_code == 200
    finally:
        settings.max_inflight_sheddable = orig
