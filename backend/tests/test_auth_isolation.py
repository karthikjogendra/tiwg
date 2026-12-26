import hashlib

from sqlalchemy import func, select

from app.models import AuthToken, Restaurant, User


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_signup_login_logout_and_hashed_storage(client, db):
    res = client.post(
        "/api/auth/signup",
        json={
            "email": "Alice@Example.com",
            "password": "strong-password-123",
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["Peanut", "peanut", "dairy"],
            "default_budget": 450,
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    token = body["token"]
    assert body["profile"]["email"] == "alice@example.com"
    assert body["profile"]["allergens"] == ["dairy", "peanut"]
    assert body["profile"]["default_budget"] == 450

    # Password and raw token must never be stored in plaintext.
    user = db.scalar(select(User).where(User.email == "alice@example.com"))
    assert user is not None
    assert user.password_hash != "strong-password-123"
    assert "argon2" in user.password_hash

    stored_tokens = db.scalars(select(AuthToken).where(AuthToken.user_id == user.id)).all()
    assert len(stored_tokens) == 1
    assert stored_tokens[0].token_hash != token
    assert stored_tokens[0].token_hash == hashlib.sha256(token.encode("utf-8")).hexdigest()

    # Duplicate email rejected.
    dup = client.post(
        "/api/auth/signup",
        json={
            "email": "alice@example.com",
            "password": "another-password-123",
            "city": "Mumbai",
        },
    )
    assert dup.status_code == 409

    # Wrong password rejected.
    bad_login = client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "wrong"},
    )
    assert bad_login.status_code == 401

    # Valid login issues a fresh second token.
    login_res = client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "strong-password-123"},
    )
    assert login_res.status_code == 200
    token2 = login_res.json()["token"]
    assert token2 != token

    # Logout revokes only the token presented.
    assert client.post("/api/auth/logout", headers=_auth(token)).status_code == 200
    assert client.get("/api/profile", headers=_auth(token)).status_code == 401
    assert client.get("/api/profile", headers=_auth(token2)).status_code == 200


def test_eval_token_creates_distinct_users_and_city_average_location(client, db):
    r1 = client.post(
        "/api/eval/token",
        json={"diet": "jain", "allergens": ["gluten"], "city": "Mumbai"},
    )
    r2 = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Mumbai", "budget": 600},
    )
    assert r1.status_code == 201 and r2.status_code == 201
    t1, t2 = r1.json()["token"], r2.json()["token"]
    assert t1 != t2

    p1 = client.get("/api/profile", headers=_auth(t1)).json()
    p2 = client.get("/api/profile", headers=_auth(t2)).json()
    assert p1["user_id"] != p2["user_id"]
    assert p1["default_budget"] is None
    assert p2["default_budget"] == 600

    avg_lat, avg_lng = db.execute(
        select(func.avg(Restaurant.lat), func.avg(Restaurant.lng)).where(Restaurant.city == "Mumbai")
    ).one()
    assert abs(p1["lat"] - round(float(avg_lat), 6)) < 1e-6
    assert abs(p1["lng"] - round(float(avg_lng), 6)) < 1e-6


def test_profile_isolation_and_auth_enforcement(client):
    assert client.get("/api/profile").status_code == 401
    assert client.get("/api/profile", headers=_auth("bogus-token")).status_code == 401

    a = client.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Delhi", "budget": 300})
    b = client.post("/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Pune", "budget": 900})
    t_a, t_b = a.json()["token"], b.json()["token"]

    prof_a = client.get("/api/profile", headers=_auth(t_a)).json()
    prof_b = client.get("/api/profile", headers=_auth(t_b)).json()

    # Supplying another user's user_id in query string is ignored; returns own profile.
    r_query = client.get(f"/api/profile?user_id={prof_b['user_id']}", headers=_auth(t_a))
    assert r_query.status_code == 200
    assert r_query.json()["user_id"] == prof_a["user_id"]

    # Supplying user_id in update body is rejected (extra="forbid").
    r_inject = client.put(
        "/api/profile",
        headers=_auth(t_a),
        json={"user_id": prof_b["user_id"], "diet": "nonveg"},
    )
    assert r_inject.status_code == 422

    # Updating A's profile never touches B's profile.
    r_upd = client.put("/api/profile", headers=_auth(t_a), json={"allergens": ["dairy", "peanut"]})
    assert r_upd.status_code == 200
    assert r_upd.json()["allergens"] == ["dairy", "peanut"]

    prof_b_after = client.get("/api/profile", headers=_auth(t_b)).json()
    assert prof_b_after == prof_b

    # Unsupported city fails cleanly.
    bad_city = client.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Atlantis"})
    assert bad_city.status_code == 400
