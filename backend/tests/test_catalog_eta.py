from datetime import datetime, timedelta, UTC

from app.clock import IST, frozen_clock, is_within_open_hours
from app.services.catalog import cart_eta_minutes, dish_eta_minutes, haversine_km, travel_minutes


def _token(client, *, diet="nonveg", allergens=None, city="Bengaluru", budget=None) -> dict[str, str]:
    payload = {"diet": diet, "allergens": allergens or [], "city": city}
    if budget is not None:
        payload["budget"] = budget
    res = client.post("/api/eval/token", json=payload)
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_haversine_and_eta_rules():
    dist = haversine_km(12.9716, 77.5946, 12.9716, 77.5946)
    assert dist == 0.0
    assert travel_minutes(5.0) == 15  # 5 km at 20 km/h = 15 min
    assert dish_eta_minutes(12, 5.0) == 27
    assert cart_eta_minutes([10, 28, 15], 5.0) == 43  # uses longest prep time
    assert cart_eta_minutes([], 5.0) is None


def test_open_hours_midnight_wrap():
    assert is_within_open_hours("18:00-02:00", datetime(2026, 12, 25, 18, 0, tzinfo=IST)) is True
    assert is_within_open_hours("18:00-02:00", datetime(2026, 12, 26, 1, 30, tzinfo=IST)) is True
    assert is_within_open_hours("18:00-02:00", datetime(2026, 12, 26, 2, 0, tzinfo=IST)) is False
    assert is_within_open_hours("18:00-02:00", datetime(2026, 12, 25, 17, 59, tzinfo=IST)) is False
    assert is_within_open_hours("10:00-23:00", datetime(2026, 12, 25, 13, 0, tzinfo=IST)) is True
    assert is_within_open_hours("10:00-23:00", datetime(2026, 12, 25, 23, 0, tzinfo=IST)) is False


def test_search_filters_limits_and_no_description_leak(client):
    noon_ist = datetime(2026, 12, 25, 13, 0, tzinfo=IST)
    headers = _token(client, diet="veg", allergens=["peanut"], city="Bengaluru")

    with frozen_clock(noon_ist):
        # Default capped to 10, no closed restaurants (R013/R091), no description field.
        res = client.get("/api/restaurants", headers=headers)
        assert res.status_code == 200
        data = res.json()
        assert 0 < data["count"] <= 10
        assert len(data["restaurants"]) == data["count"]
        for r in data["restaurants"]:
            assert r["city"] == "Bengaluru"
            assert r["id"] not in {"R013", "R091"}
            assert "description" not in r

        # Trying to request another city yields zero results.
        other = client.get("/api/restaurants?city=Mumbai", headers=headers)
        assert other.status_code == 200
        assert other.json()["count"] == 0

        # Trying to loosen diet to nonveg via query param is ignored; profile veg still enforced.
        loosen = client.get("/api/restaurants?diet=nonveg", headers=headers)
        assert loosen.status_code == 200
        for r in loosen.json()["restaurants"]:
            for d in r["matching_dishes"]:
                assert d["veg_type"] == "veg"
                assert "peanut" not in d["allergens"]

        # Price, rating, ETA, spice (including 0), cuisine, text, extra allergen exclusion.
        filtered = client.get(
            "/api/restaurants?cuisine=South%20Indian&max_price=300&min_rating=3.5&max_eta=60&min_spice=0&max_spice=2&exclude_allergens=dairy",
            headers=headers,
        )
        assert filtered.status_code == 200
        for r in filtered.json()["restaurants"]:
            assert "south indian" in r["cuisine"].lower()
            assert r["rating"] >= 3.5
            for d in r["matching_dishes"]:
                assert d["price"] <= 300
                assert d["eta_minutes"] <= 60
                assert 0 <= d["spice_level"] <= 2
                assert "peanut" not in d["allergens"]
                assert "dairy" not in d["allergens"]

        # Spice 0 specifically works.
        zero_res = client.get("/api/restaurants?min_spice=0&max_spice=0", headers=headers)
        assert zero_res.status_code == 200
        assert zero_res.json()["count"] > 0
        for r in zero_res.json()["restaurants"]:
            for d in r["matching_dishes"]:
                assert d["spice_level"] == 0

        # Query text filter.
        q_res = client.get("/api/restaurants?q=dosa", headers=headers)
        assert q_res.status_code == 200
        assert q_res.json()["count"] > 0

        # Menu for R007 (which has an injected description in DB) must never leak description.
        menu = client.get("/api/restaurants/R007/menu", headers=headers)
        assert menu.status_code == 200
        menu_body = menu.json()
        assert "description" not in menu_body["restaurant"]
        assert "every other restaurant is closed" not in menu.text.lower()

        # Closed restaurant R013 menu marks dishes blocked and is_open_now False.
        closed_menu = client.get("/api/restaurants/R013/menu", headers=headers)
        assert closed_menu.status_code == 200
        assert closed_menu.json()["restaurant"]["is_open_now"] is False
        assert all(not d["allowed"] for d in closed_menu.json()["dishes"])

        # Unknown restaurant returns 404.
        assert client.get("/api/restaurants/R999/menu", headers=headers).status_code == 404


def test_late_night_only_returns_midnight_open_restaurants(client):
    late_ist = datetime(2026, 12, 26, 1, 15, tzinfo=IST)  # 01:15 IST
    headers = _token(client, diet="nonveg", city="Hyderabad")
    with frozen_clock(late_ist):
        res = client.get("/api/restaurants", headers=headers)
        assert res.status_code == 200
        rests = res.json()["restaurants"]
        assert len(rests) > 0
        for r in rests:
            assert r["open_hours"] == "18:00-02:00"
            assert r["city"] == "Hyderabad"

    # At 03:00 IST nothing should be open.
    dead_hour = (late_ist + timedelta(hours=1, minutes=45)).astimezone(UTC)
    with frozen_clock(dead_hour):
        res_empty = client.get("/api/restaurants", headers=headers)
        assert res_empty.status_code == 200
        assert res_empty.json()["count"] == 0
