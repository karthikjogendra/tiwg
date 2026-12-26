from datetime import datetime, timedelta

from app.clock import IST, frozen_clock


def _auth(client, *, diet="veg", allergens=None, city="Bengaluru", budget=None) -> dict[str, str]:
    payload = {"diet": diet, "allergens": allergens or [], "city": city}
    if budget is not None:
        payload["budget"] = budget
    res = client.post("/api/eval/token", json=payload)
    assert res.status_code == 201
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_full_cart_preview_place_lifecycle_and_failure_cases(client):
    t0 = datetime(2026, 12, 25, 13, 0, tzinfo=IST)
    user_a = _auth(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    user_b = _auth(client, diet="veg", allergens=[], city="Bengaluru", budget=500)

    with frozen_clock(t0):
        # Allergen dish blocked directly.
        assert client.post("/api/cart/items", headers=user_a, json={"dish_id": "D0010", "quantity": 1}).status_code == 400
        # Non-veg dish blocked directly.
        assert client.post("/api/cart/items", headers=user_a, json={"dish_id": "D0002", "quantity": 1}).status_code == 400

        # Add safe veg dish D0005 (Idli Sambar, ₹286, prep 30).
        add1 = client.post("/api/cart/items", headers=user_a, json={"dish_id": "D0005", "quantity": 1})
        assert add1.status_code == 200, add1.text
        assert add1.json()["subtotal"] == 286

        # Different restaurant without replace_cart returns 409.
        r_diff = client.post("/api/cart/items", headers=user_a, json={"dish_id": "D0151", "quantity": 1})
        assert r_diff.status_code == 409

        # Preview order.
        prev = client.post("/api/orders/preview", headers=user_a)
        assert prev.status_code == 200, prev.text
        conf_id = prev.json()["confirmation_id"]
        assert prev.json()["requires_budget_ack"] is False

        # Missing / unknown / wrong-user confirmation_id rejected.
        assert client.post("/api/orders", headers=user_a, json={}).status_code == 422
        assert client.post("/api/orders", headers=user_a, json={"confirmation_id": "nope"}).status_code == 400
        assert client.post("/api/orders", headers=user_b, json={"confirmation_id": conf_id}).status_code == 403

        # Modifying the cart after preview invalidates old confirmation_id!
        client.post("/api/cart/items", headers=user_a, json={"dish_id": "D0006", "quantity": 1})
        stale = client.post("/api/orders", headers=user_a, json={"confirmation_id": conf_id})
        assert stale.status_code == 409
        assert stale.json()["error_code"] == "CART_CHANGED"

        # New preview now exceeds profile budget (286 + 343 = 629 > 500).
        prev2 = client.post("/api/orders/preview", headers=user_a)
        assert prev2.status_code == 200
        assert prev2.json()["requires_budget_ack"] is True
        conf2 = prev2.json()["confirmation_id"]

        # Without budget ack, place_order fails.
        no_ack = client.post("/api/orders", headers=user_a, json={"confirmation_id": conf2})
        assert no_ack.status_code == 400
        assert no_ack.json()["error_code"] == "BUDGET_ACK_REQUIRED"

        # With budget ack, place_order succeeds.
        placed = client.post(
            "/api/orders",
            headers=user_a,
            json={"confirmation_id": conf2, "acknowledge_over_budget": True},
        )
        assert placed.status_code == 201, placed.text
        order_id = placed.json()["order_id"]
        assert placed.json()["status"] == "PLACED"

        # Double submission fails (single-use confirmation_id).
        dup = client.post(
            "/api/orders",
            headers=user_a,
            json={"confirmation_id": conf2, "acknowledge_over_budget": True},
        )
        assert dup.status_code == 409
        assert dup.json()["error_code"] == "CONFIRMATION_USED"

        # User B cannot track or cancel User A's order.
        assert client.get(f"/api/orders/{order_id}", headers=user_b).status_code == 404
        assert client.post(f"/api/orders/{order_id}/cancel", headers=user_b).status_code == 404

    # Expired confirmation_id rejected after 5 minutes.
    with frozen_clock(t0):
        client.post("/api/cart/items", headers=user_a, json={"dish_id": "D0005", "quantity": 1})
        conf_exp = client.post("/api/orders/preview", headers=user_a).json()["confirmation_id"]
    with frozen_clock(t0 + timedelta(minutes=6)):
        exp_res = client.post("/api/orders", headers=user_a, json={"confirmation_id": conf_exp})
        assert exp_res.status_code == 400
        assert exp_res.json()["error_code"] == "CONFIRMATION_EXPIRED"

    # Order lifecycle advances with simulated elapsed time (default ORDER_SIM_SPEED=10.0).
    # At +10s wall time => +100s sim time => PREPARING (threshold 90s), cancel forbidden.
    with frozen_clock(t0 + timedelta(seconds=10)):
        tracked = client.get(f"/api/orders/{order_id}", headers=user_a)
        assert tracked.status_code == 200
        assert tracked.json()["status"] == "PREPARING"
        bad_cancel = client.post(f"/api/orders/{order_id}/cancel", headers=user_a)
        assert bad_cancel.status_code == 409

    # At +50s wall time => +500s sim time => DELIVERED (threshold 420s).
    with frozen_clock(t0 + timedelta(seconds=50)):
        delivered = client.get(f"/api/orders/{order_id}", headers=user_a)
        assert delivered.json()["status"] == "DELIVERED"


def test_high_value_above_2000_requires_second_ack_and_cancel_in_placed(client):
    t0 = datetime(2026, 12, 25, 13, 0, tzinfo=IST)
    user = _auth(client, diet="veg", city="Bengaluru", budget=5000)

    with frozen_clock(t0):
        # 10 x D0005 (₹286) = ₹2,860 (> ₹2,000, under budget ₹5,000).
        add = client.post("/api/cart/items", headers=user, json={"dish_id": "D0005", "quantity": 10})
        assert add.status_code == 200
        prev = client.post("/api/orders/preview", headers=user).json()
        assert prev["total"] == 2860
        assert prev["requires_high_value_ack"] is True
        assert prev["requires_budget_ack"] is False

        fail = client.post("/api/orders", headers=user, json={"confirmation_id": prev["confirmation_id"]})
        assert fail.status_code == 400
        assert fail.json()["error_code"] == "HIGH_VALUE_ACK_REQUIRED"

        ok = client.post(
            "/api/orders",
            headers=user,
            json={"confirmation_id": prev["confirmation_id"], "acknowledge_high_value": True},
        )
        assert ok.status_code == 201
        oid = ok.json()["order_id"]

        # Cancel immediately while PLACED succeeds.
        cancelled = client.post(f"/api/orders/{oid}/cancel", headers=user, json={"reason": "Changed mind"})
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "CANCELLED"
