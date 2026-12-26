"""Hashed single-use OTP authentication challenges (SHA-256, 5-min TTL, max 5 attempts)."""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import city_default_location, hash_password, issue_token, normalize_allergens
from app.clock import get_now
from app.config import settings
from app.models import OtpChallenge, Profile, User


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _hash_code(identifier: str, code: str) -> str:
    return hashlib.sha256(f"{identifier}:{code}".encode()).hexdigest()


def request_otp(db: Session, identifier: str) -> dict:
    ident = identifier.strip().lower()
    if len(ident) < 5 or ("@" not in ident and not ident.replace("+", "").isdigit()):
        raise ValueError("Provide a valid email address or phone number.")

    now = get_now()
    code = f"{secrets.randbelow(1_000_000):06d}"
    challenge = OtpChallenge(
        identifier=ident,
        code_hash=_hash_code(ident, code),
        attempts=0,
        expires_at=now + timedelta(minutes=max(settings.otp_ttl_minutes, 1)),
    )
    db.add(challenge)
    db.commit()

    resp = {
        "challenge_id": challenge.id,
        "identifier": ident,
        "expires_at": _ensure_utc(challenge.expires_at).isoformat(),
        "sent": True,
    }
    if settings.dev_expose_otp:
        resp["dev_otp"] = code
    return resp


def verify_otp(
    db: Session,
    *,
    challenge_id: str,
    code: str,
    city: str = "Bengaluru",
    diet: str = "veg",
    allergens: list[str] | None = None,
) -> tuple[User, Profile, str]:
    now = get_now()
    ch = db.get(OtpChallenge, challenge_id)
    if ch is None:
        raise ValueError("Invalid OTP challenge.")
    if ch.consumed_at is not None:
        raise ValueError("OTP already used.")
    if now >= _ensure_utc(ch.expires_at):
        raise ValueError("OTP expired. Request a new code.")
    if ch.attempts >= settings.otp_max_attempts:
        raise ValueError("Too many failed attempts. Request a new OTP.")

    expected_hash = _hash_code(ch.identifier, code.strip())
    if not hmac.compare_digest(expected_hash, ch.code_hash):
        ch.attempts += 1
        db.commit()
        raise ValueError("Incorrect OTP code.")

    ch.consumed_at = now
    email = ch.identifier if "@" in ch.identifier else f"{ch.identifier.replace('+', '')}@phone.twiggy.local"
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        canonical_city, lat, lng = city_default_location(db, city)
        user = User(email=email, password_hash=hash_password(secrets.token_urlsafe(24)), is_eval=False)
        db.add(user)
        db.flush()
        profile = Profile(
            user_id=user.id,
            address=f"{canonical_city} Central (default)",
            city=canonical_city,
            lat=lat,
            lng=lng,
            diet=diet,
            allergens=normalize_allergens(allergens),
            default_budget=500,
        )
        db.add(profile)
    else:
        profile = db.get(Profile, user.id)
        if profile is None:
            raise ValueError("User profile missing.")

    token = issue_token(db, user.id)
    db.commit()
    return user, profile, token
