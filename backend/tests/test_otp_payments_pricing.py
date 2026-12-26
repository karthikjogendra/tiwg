"""Tests for OTP auth, India GST bill breakdown, idempotent payments, double-entry ledger, and signed webhooks."""

import hashlib
import hmac
import json
from datetime import datetime, timedelta

from sqlalchemy import func, select

from app.clock import IST, frozen_clock
from app.config import settings
from app.models import LedgerEntry, OtpChallenge
from app.services.pricing import compute_bill_breakdown


def test_india_gst_bill_breakdown_integer_math():
    bill = compute_bill_breakdown(300, distance_km=5.0)
    assert bill["currency"] == "INR"
    assert bill["item_total_rs"] == 300
    assert bill["packaging_fee_rs"] == 15
    assert bill["delivery_fee_rs"] == 50  # 20 + 5*6
    assert bill["platform_fee_rs"] == 10
    assert bill["gst_food_5pct_paise"] == 1575  # 5% of 31500 paise
    assert bill["gst_platform_18pct_paise"] == 180  # 18% of 1000 paise
    assert bill["grand_total_paise"] == 30000 + 1500 + 5000 + 1000 + 1575 + 180

    # Free delivery above ₹599.
    big = compute_bill_breakdown(650, distance_km=8.0)
    assert big["delivery_fee_rs"] == 0
    assert big["free_delivery_applied"] is True


def test_otp_hashed_storage_expiry_lockout_and_single_use(client, db, monkeypatch):
    monkeypatch.setattr(settings, "dev_expose_otp", True)
    t0 = datetime(2026, 12, 25, 13, 0, tzinfo=IST)

    with frozen_clock(t0):
        req = client.post("/api/auth/otp/request", json={"identifier": "+919876543210"})
        assert req.status_code == 200
        body = req.json()
        cid = body["challenge_id"]
        otp_code = body["dev_otp"]
        assert len(otp_code) == 6

        # Raw OTP code is never stored in DB.
        row = db.get(OtpChallenge, cid)
        assert row is not None and otp_code not in row.code_hash

        # 5 wrong attempts lock the challenge.
        for _ in range(5):
            bad = client.post("/api/auth/otp/verify", json={"challenge_id": cid, "code": "000000" if otp_code != "000000" else "999999"})
            assert bad.status_code == 400
        locked = client.post("/api/auth/otp/verify", json={"challenge_id": cid, "code": otp_code})
        assert locked.status_code == 400 and "attempts" in locked.json()["detail"].lower()

        # Fresh challenge succeeds once, sets HttpOnly cookie, and cannot be replayed.
        req2 = client.post("/api/auth/otp/request", json={"identifier": "otp@example.com"})
        cid2, code2 = req2.json()["challenge_id"], req2.json()["dev_otp"]
        ok = client.post("/api/auth/otp/verify", json={"challenge_id": cid2, "code": code2, "city": "Mumbai", "diet": "jain"})
        assert ok.status_code == 200
        assert "httponly" in ok.headers.get("set-cookie", "").lower()
        assert ok.json()["profile"]["city"] == "Mumbai"

        replay = client.post("/api/auth/otp/verify", json={"challenge_id": cid2, "code": code2})
        assert replay.status_code == 400

        # Expired OTP rejected.
        req3 = client.post("/api/auth/otp/request", json={"identifier": "exp@example.com"})
        cid3, code3 = req3.json()["challenge_id"], req3.json()["dev_otp"]

    with frozen_clock(t0 + timedelta(minutes=6)):
        exp = client.post("/api/auth/otp/verify", json={"challenge_id": cid3, "code": code3})
        assert exp.status_code == 400 and "expired" in exp.json()["detail"].lower()


def test_idempotent_payments_signed_webhook_double_entry_ledger_and_refund(client, db):
    t0 = datetime(2026, 12, 25, 13, 0, tzinfo=IST)
    with frozen_clock(t0):
        tok = client.post("/api/eval/token", json={"diet": "veg", "city": "Bengaluru", "budget": 1000}).json()["token"]
        headers = {"Authorization": f"Bearer {tok}"}

        client.post("/api/cart/items", headers=headers, json={"dish_id": "D0005", "quantity": 1})
        prev = client.post("/api/orders/preview", headers=headers).json()
        assert "bill_breakdown" in prev
        assert prev["bill_breakdown"]["grand_total_paise"] > prev["total"] * 100

        placed = client.post("/api/orders", headers=headers, json={"confirmation_id": prev["confirmation_id"]}).json()
        oid = placed["order_id"]

        # Create payment intent twice with same idempotency_key -> identical payment, no double charge.
        p1 = client.post("/api/payments/intents", headers=headers, json={"order_id": oid, "method": "UPI", "idempotency_key": "idem-order-key-001"})
        p2 = client.post("/api/payments/intents", headers=headers, json={"order_id": oid, "method": "UPI", "idempotency_key": "idem-order-key-001"})
        assert p1.status_code == 201 and p2.status_code == 201
        assert p1.json()["payment_id"] == p2.json()["payment_id"]
        assert p1.json()["amount_paise"] == prev["bill_breakdown"]["grand_total_paise"]

        pay_id = p1.json()["payment_id"]
        prov_oid = p1.json()["provider_order_id"]

        payload_bytes = json.dumps({
            "event_id": "evt_capture_001",
            "event_type": "payment.captured",
            "provider_order_id": prov_oid,
            "provider_payment_id": "pay_mock_001",
        }).encode("utf-8")

        # Tampered signature rejected.
        bad_wh = client.post("/api/payments/webhook", content=payload_bytes, headers={"Content-Type": "application/json", "X-Razorpay-Signature": "deadbeef"})
        assert bad_wh.status_code == 401

        # Valid HMAC webhook captures payment & writes balanced double-entry ledger (sum == 0).
        sig = hmac.new(settings.payment_webhook_secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
        ok_wh = client.post("/api/payments/webhook", content=payload_bytes, headers={"Content-Type": "application/json", "X-Razorpay-Signature": sig})
        assert ok_wh.status_code == 200
        assert ok_wh.json()["status"] == "CAPTURED"
        assert ok_wh.json()["ledger_balance_paise"] == 0

        # Duplicate webhook event is safely ignored.
        dup_wh = client.post("/api/payments/webhook", content=payload_bytes, headers={"Content-Type": "application/json", "X-Razorpay-Signature": sig})
        assert dup_wh.status_code == 200 and dup_wh.json()["duplicate"] is True

        # Refund posts exact opposite double-entry rows -> sum across entire payment stays 0.
        ref = client.post(f"/api/payments/{pay_id}/refund", headers=headers)
        assert ref.status_code == 200
        assert ref.json()["status"] == "REFUNDED"
        assert ref.json()["ledger_balanced"] is True
        net = db.scalar(select(func.coalesce(func.sum(LedgerEntry.amount_paise), 0)).where(LedgerEntry.payment_id == pay_id))
        assert net == 0
