"""Idempotent payments service with append-only double-entry paise ledger and signed webhooks."""

import hashlib
import hmac
import json
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.clock import get_now
from app.config import settings
from app.models import LedgerEntry, Order, Payment, PaymentWebhookEvent, Profile, Restaurant
from app.services.catalog import haversine_km
from app.services.pricing import compute_bill_breakdown

VALID_METHODS = {"UPI", "CARD", "WALLET", "COD"}
PLATFORM_COMMISSION_BPS = 1500  # 15% commission on item total


def verify_webhook_signature(raw_body: bytes, signature_hex: str) -> bool:
    if not signature_hex:
        return False
    expected = hmac.new(
        settings.payment_webhook_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature_hex.strip().lower())


def serialize_payment(db: Session, payment: Payment) -> dict:
    entries = db.scalars(
        select(LedgerEntry).where(LedgerEntry.payment_id == payment.id).order_by(LedgerEntry.created_at, LedgerEntry.id)
    ).all()
    balance = sum(e.amount_paise for e in entries)
    return {
        "payment_id": payment.id,
        "order_id": payment.order_id,
        "method": payment.method,
        "provider": payment.provider,
        "provider_order_id": payment.provider_order_id,
        "provider_payment_id": payment.provider_payment_id,
        "idempotency_key": payment.idempotency_key,
        "amount_paise": payment.amount_paise,
        "amount_rs": round(payment.amount_paise / 100, 2),
        "currency": payment.currency,
        "status": payment.status,
        "ledger_balanced": balance == 0,
        "ledger_entries": [
            {
                "tx_id": e.tx_id,
                "account": e.account,
                "amount_paise": e.amount_paise,
                "entry_type": e.entry_type,
            }
            for e in entries
        ],
    }


def _compute_order_bill_paise(db: Session, order: Order, profile: Profile) -> tuple[int, dict]:
    rest = db.get(Restaurant, order.restaurant_id)
    dist = haversine_km(profile.lat, profile.lng, rest.lat, rest.lng) if rest else 0.0
    bill = compute_bill_breakdown(order.total, dist)
    return int(bill["grand_total_paise"]), bill


def create_payment_intent(
    db: Session,
    user_id: str,
    *,
    order_id: str,
    method: str,
    idempotency_key: str,
) -> dict:
    method_norm = method.strip().upper()
    if method_norm not in VALID_METHODS:
        raise ValueError(f"Unsupported payment method: {method}")
    key = idempotency_key.strip()
    if len(key) < 8:
        raise ValueError("idempotency_key must be at least 8 characters.")

    existing = db.scalar(select(Payment).where(Payment.idempotency_key == key))
    if existing is not None:
        if existing.user_id != user_id:
            raise PermissionError("Idempotency key belongs to another user.")
        return serialize_payment(db, existing)

    order = db.get(Order, order_id)
    if order is None or order.user_id != user_id:
        raise LookupError(f"Order not found: {order_id}")
    profile = db.get(Profile, user_id)
    if profile is None:
        raise LookupError("Profile not found.")

    grand_paise, _bill = _compute_order_bill_paise(db, order, profile)
    payment = Payment(
        id=f"PAY-{uuid4().hex[:10].upper()}",
        order_id=order.id,
        user_id=user_id,
        method=method_norm,
        provider="mock_razorpay",
        provider_order_id=f"order_{uuid4().hex[:14]}",
        idempotency_key=key,
        amount_paise=grand_paise,
        currency="INR",
        status="PENDING",
    )
    db.add(payment)
    db.commit()
    return serialize_payment(db, payment)


def _post_capture_ledger(db: Session, payment: Payment, order: Order, bill: dict) -> None:
    """Post balanced double-entry rows summing strictly to 0 paise."""
    tx_id = f"TX-{uuid4().hex[:10].upper()}"
    now = get_now()
    total_paise = payment.amount_paise

    # Split: GST -> gst_payable, delivery -> delivery_partner, platform fee + 15% food commission -> platform_revenue, rest -> restaurant.
    gst_paise = int(bill["gst_food_5pct_paise"]) + int(bill["gst_platform_18pct_paise"])
    delivery_paise = int(bill["delivery_fee_rs"]) * 100
    platform_fee_paise = int(bill["platform_fee_rs"]) * 100
    item_plus_pack_paise = int(bill["item_total_rs"] + bill["packaging_fee_rs"]) * 100
    commission_paise = (item_plus_pack_paise * PLATFORM_COMMISSION_BPS + 5000) // 10000
    restaurant_paise = item_plus_pack_paise - commission_paise
    platform_total_paise = platform_fee_paise + commission_paise

    rows = [
        LedgerEntry(tx_id=tx_id, payment_id=payment.id, account=f"customer:{payment.user_id}", amount_paise=-total_paise, entry_type="DEBIT_CUSTOMER", created_at=now),
        LedgerEntry(tx_id=tx_id, payment_id=payment.id, account=f"restaurant:{order.restaurant_id}", amount_paise=restaurant_paise, entry_type="CREDIT_RESTAURANT", created_at=now),
        LedgerEntry(tx_id=tx_id, payment_id=payment.id, account="delivery_partner_pool", amount_paise=delivery_paise, entry_type="CREDIT_DELIVERY", created_at=now),
        LedgerEntry(tx_id=tx_id, payment_id=payment.id, account="platform_revenue", amount_paise=platform_total_paise, entry_type="CREDIT_PLATFORM", created_at=now),
        LedgerEntry(tx_id=tx_id, payment_id=payment.id, account="gst_payable", amount_paise=gst_paise, entry_type="CREDIT_GST", created_at=now),
    ]
    assert sum(r.amount_paise for r in rows) == 0, "Double-entry ledger must sum to zero"
    for r in rows:
        if r.amount_paise != 0:
            db.add(r)


def capture_payment(db: Session, payment: Payment, *, provider_payment_id: str | None = None) -> dict:
    if payment.status == "CAPTURED":
        return serialize_payment(db, payment)
    if payment.status not in ("PENDING", "AUTHORIZED"):
        raise ValueError(f"Cannot capture payment in status {payment.status}")

    order = db.get(Order, payment.order_id)
    profile = db.get(Profile, payment.user_id)
    if order is None or profile is None:
        raise LookupError("Order or profile missing for payment capture.")

    _grand_paise, bill = _compute_order_bill_paise(db, order, profile)
    payment.status = "CAPTURED"
    payment.provider_payment_id = provider_payment_id or f"pay_{uuid4().hex[:14]}"
    payment.updated_at = get_now()
    _post_capture_ledger(db, payment, order, bill)
    db.commit()
    return serialize_payment(db, payment)


def refund_payment(db: Session, user_id: str, payment_id: str) -> dict:
    payment = db.get(Payment, payment_id)
    if payment is None or payment.user_id != user_id:
        raise LookupError(f"Payment not found: {payment_id}")
    if payment.status == "REFUNDED":
        return serialize_payment(db, payment)
    if payment.status != "CAPTURED":
        raise ValueError(f"Only CAPTURED payments can be refunded (current: {payment.status})")

    original = db.scalars(select(LedgerEntry).where(LedgerEntry.payment_id == payment.id)).all()
    tx_id = f"TX-REF-{uuid4().hex[:8].upper()}"
    now = get_now()
    for e in original:
        db.add(
            LedgerEntry(
                tx_id=tx_id,
                payment_id=payment.id,
                account=e.account,
                amount_paise=-e.amount_paise,
                entry_type=f"REFUND_{e.entry_type}",
                created_at=now,
            )
        )
    payment.status = "REFUNDED"
    payment.updated_at = now
    db.commit()
    return serialize_payment(db, payment)


def process_webhook_event(db: Session, raw_body: bytes, signature: str) -> dict:
    if not verify_webhook_signature(raw_body, signature):
        raise PermissionError("Invalid webhook HMAC signature.")

    payload = json.loads(raw_body.decode("utf-8"))
    event_id = str(payload.get("event_id") or "").strip()
    event_type = str(payload.get("event_type") or "").strip()
    provider_order_id = str(payload.get("provider_order_id") or "").strip()
    provider_payment_id = payload.get("provider_payment_id")
    if not event_id or not event_type or not provider_order_id:
        raise ValueError("Missing required webhook fields.")

    # Idempotent dedupe: duplicate deliveries return 200 without re-posting ledger rows.
    if db.get(PaymentWebhookEvent, event_id) is not None:
        return {"event_id": event_id, "duplicate": True}

    payment = db.scalar(select(Payment).where(Payment.provider_order_id == provider_order_id))
    if payment is None:
        raise LookupError(f"Unknown provider_order_id: {provider_order_id}")

    db.add(
        PaymentWebhookEvent(
            event_id=event_id,
            event_type=event_type,
            payload_sha256=hashlib.sha256(raw_body).hexdigest(),
            processed_at=get_now(),
        )
    )
    if event_type == "payment.captured":
        capture_payment(db, payment, provider_payment_id=provider_payment_id)
    elif event_type == "payment.failed" and payment.status == "PENDING":
        payment.status = "FAILED"
        payment.updated_at = get_now()
        db.commit()
    else:
        db.commit()

    total_balance = db.scalar(
        select(func.coalesce(func.sum(LedgerEntry.amount_paise), 0)).where(LedgerEntry.payment_id == payment.id)
    )
    return {
        "event_id": event_id,
        "duplicate": False,
        "payment_id": payment.id,
        "status": payment.status,
        "ledger_balance_paise": int(total_balance or 0),
    }
