"""Production hardening tests: security headers, CORS, rate limit, HEAD /, token TTL, and account deletion."""

from datetime import datetime, timedelta, UTC

from app.auth import hash_token
from app.models import AuthToken, Order, User


def test_security_headers_and_head_support(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert "strict-origin-when-cross-origin" in res.headers["referrer-policy"]
    assert "default-src 'self'" in res.headers["content-security-policy"]

    # Swagger docs omits strict CSP so CDN assets remain functional.
    docs = client.get("/docs")
    assert docs.status_code == 200
    assert "content-security-policy" not in docs.headers

    # Root supports HEAD for uptime checks when frontend/dist exists.
    head_res = client.head("/")
    assert head_res.status_code in (200, 404)


def test_cors_blocks_unlisted_origin(client):
    res = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert res.status_code == 200
    assert res.headers.get("access-control-allow-origin") != "*"
    assert res.headers.get("access-control-allow-origin") != "https://evil.example"

    ok = client.get("/api/health", headers={"Origin": "http://localhost:8000"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:8000"


def test_rate_limit_triggers_429_on_auth(client):
    codes = []
    for _ in range(32):
        r = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong"})
        codes.append(r.status_code)
    assert 429 in codes


def test_expired_token_rejected_and_delete_account_cascades(client, db):
    res = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
    )
    tok = res.json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}
    uid = client.get("/api/profile", headers=headers).json()["user_id"]

    # Manually age token past TTL.
    row = db.query(AuthToken).filter(AuthToken.token_hash == hash_token(tok)).first()
    assert row is not None
    row.created_at = datetime.now(UTC) - timedelta(days=10)
    db.commit()
    assert client.get("/api/profile", headers=headers).status_code == 401

    # Fresh token can hard-delete the account and cascade PII.
    res2 = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
    )
    tok2 = res2.json()["token"]
    h2 = {"Authorization": f"Bearer {tok2}"}
    uid2 = client.get("/api/profile", headers=h2).json()["user_id"]

    del_res = client.delete("/api/profile", headers=h2)
    assert del_res.status_code == 200 and del_res.json()["deleted"] is True
    assert client.get("/api/profile", headers=h2).status_code == 401
    assert db.get(User, uid2) is None
    assert db.query(Order).filter(Order.user_id == uid2).count() == 0
    assert db.get(User, uid) is not None  # unrelated user untouched


def test_httponly_cookie_auth_and_csrf_protection(client):
    signup = client.post(
        "/api/auth/signup",
        json={
            "email": "cookie-user@example.com",
            "password": "cookie-password-123",
            "city": "Bengaluru",
            "diet": "veg",
            "allergens": ["peanut"],
            "default_budget": 400,
        },
    )
    assert signup.status_code == 201
    set_cookie = signup.headers.get("set-cookie", "").lower()
    assert "twiggy_session=" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie

    # Cookie works automatically with TestClient (no Authorization header).
    assert client.get("/api/profile").status_code == 200

    # Cross-site cookie mutation is blocked with 403 by CSRF guard.
    csrf_block = client.put(
        "/api/profile",
        headers={"Sec-Fetch-Site": "cross-site"},
        json={"diet": "nonveg"},
    )
    assert csrf_block.status_code == 403

    # Same-origin cookie mutation succeeds.
    ok_mut = client.put(
        "/api/profile",
        headers={"Sec-Fetch-Site": "same-origin"},
        json={"default_budget": 450},
    )
    assert ok_mut.status_code == 200 and ok_mut.json()["default_budget"] == 450

    # Logout revokes token and clears cookie.
    lo = client.post("/api/auth/logout", headers={"Sec-Fetch-Site": "same-origin"})
    assert lo.status_code == 200
    assert client.get("/api/profile").status_code == 401
