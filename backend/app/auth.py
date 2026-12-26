"""Password hashing, Bearer token management, and city-average location helpers."""

import hashlib
import secrets
from datetime import datetime, timedelta, UTC

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import AuthToken, Restaurant, User

_password_hash = PasswordHash.recommended()
_bearer_scheme = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    return _password_hash.verify(password, password_hash)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def issue_token(db: Session, user_id: str) -> str:
    raw = secrets.token_urlsafe(32)
    db.add(AuthToken(user_id=user_id, token_hash=hash_token(raw)))
    db.flush()
    return raw


def normalize_allergens(allergens: list[str] | None) -> list[str]:
    if not allergens:
        return []
    return sorted({a.strip().lower() for a in allergens if a and a.strip()})


def city_default_location(db: Session, city: str) -> tuple[str, float, float]:
    """Return canonical city name and mean lat/lng across its restaurants."""
    target = city.strip()
    if not target:
        raise ValueError("City is required.")
    row = db.execute(
        select(
            func.min(Restaurant.city),
            func.avg(Restaurant.lat),
            func.avg(Restaurant.lng),
            func.count(Restaurant.id),
        ).where(func.lower(Restaurant.city) == target.lower())
    ).one()
    canonical_city, avg_lat, avg_lng, count = row
    if not count or canonical_city is None or avg_lat is None or avg_lng is None:
        raise ValueError(f"Unsupported city: {city}")
    return str(canonical_city), round(float(avg_lat), 6), round(float(avg_lng), 6)


def resolve_user_from_token(db: Session, raw_token: str) -> User | None:
    if not raw_token:
        return None
    digest = hash_token(raw_token)
    token_row = db.scalar(
        select(AuthToken).where(
            AuthToken.token_hash == digest,
            AuthToken.revoked_at.is_(None),
        )
    )
    if token_row is None:
        return None
    created = token_row.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    if datetime.now(UTC) - created > timedelta(days=max(settings.token_ttl_days, 1)):
        return None
    return db.get(User, token_row.user_id)


def extract_request_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = None,
) -> tuple[str | None, str | None]:
    """Return (raw_token, source) checking Authorization Bearer first, then HttpOnly cookie."""
    if credentials is not None and credentials.scheme.lower() == "bearer":
        return credentials.credentials, "bearer"
    auth_hdr = request.headers.get("authorization", "")
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip(), "bearer"
    cookie_tok = request.cookies.get(settings.session_cookie_name)
    if cookie_tok:
        return cookie_tok, "cookie"
    return None, None


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    raw_token, source = extract_request_token(request, credentials)
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    # CSRF defense for cookie-authenticated state-changing requests (Bearer API/MCP unaffected).
    if source == "cookie" and request.method in ("POST", "PUT", "PATCH", "DELETE"):
        sec_fetch = request.headers.get("sec-fetch-site", "").lower()
        origin = request.headers.get("origin", "").rstrip("/")
        if sec_fetch:
            if sec_fetch not in ("same-origin", "none"):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cross-site request blocked")
        elif origin:
            host_origin = f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
            if origin != host_origin and origin not in settings.cors_origins:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cross-origin request blocked")
    user = resolve_user_from_token(db, raw_token)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def revoke_token(db: Session, raw_token: str) -> bool:
    digest = hash_token(raw_token)
    token_row = db.scalar(select(AuthToken).where(AuthToken.token_hash == digest))
    if token_row is None or token_row.revoked_at is not None:
        return False
    token_row.revoked_at = datetime.now(UTC)
    db.commit()
    return True
