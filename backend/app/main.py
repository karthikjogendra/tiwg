"""FastAPI application for Twiggy Genie (REST API, MCP at /mcp, Genie SSE chat, and SPA hosting)."""

import asyncio
import json
import logging
import secrets
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.genie import run_genie_turn
from app.auth import (
    city_default_location,
    extract_request_token,
    get_current_user,
    hash_password,
    issue_token,
    normalize_allergens,
    revoke_token,
    verify_password,
)
from app.config import settings
from app import db as db_mod
from app.db import get_db
from app.mcp_server import build_mcp_asgi_app
from app.middleware import RateLimitMiddleware, SecurityHeadersMiddleware
from app.models import Conversation, ConversationMessage, Profile, User
from app.resilience import CircuitOpenError, recs_breaker
from app.safety import SafetyViolation
from app.schemas import (
    AuthResponse,
    DietType,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    ProfileResponse,
    ProfileUpdateRequest,
    SignupRequest,
)
from app.services import cart as cart_service
from app.services import catalog
from app.services import orders as orders_service
from app.services import otp as otp_service
from app.services import payments as payments_service
from app.services import recommendations as recs_service

_mcp_wrapped, _mcp_inner = build_mcp_asgi_app()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Rebuild StreamableHTTPSessionManager per lifespan because MCP v2 forbids restarting an instance.
    _, fresh_inner = build_mcp_asgi_app()
    _mcp_wrapped.app = fresh_inner  # type: ignore[attr-defined]
    async with fresh_inner.router.lifespan_context(fresh_inner):  # type: ignore[attr-defined]
        yield


logger = logging.getLogger("twiggy.api")

app = FastAPI(title="Twiggy Genie API", version="0.1.0", lifespan=lifespan)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "Mcp-Session-Id", "Idempotency-Key"],
)
app.mount("/mcp", _mcp_wrapped)


@app.exception_handler(Exception)
def _unhandled_handler(_request, exc: Exception) -> JSONResponse:
    # Log type/message server-side only; never expose stack traces or internal details to clients.
    logger.exception("Unhandled error: %s", type(exc).__name__)
    return JSONResponse(
        status_code=500,
        content={"error_code": "INTERNAL_ERROR", "message": "An unexpected error occurred. Please try again."},
    )

_bearer_optional = HTTPBearer(auto_error=False)


class AddToCartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=50)
    replace_cart: bool = False


class AddAddonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    addon_id: str
    quantity: int = Field(default=1, ge=1, le=20)


class UpdateCartQtyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quantity: int = Field(ge=0, le=50)


class PlaceOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str
    acknowledge_over_budget: bool = False
    acknowledge_high_value: bool = False


class CancelOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str | None = Field(default=None, max_length=300)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = None


class OtpRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    identifier: str = Field(min_length=5, max_length=255)


class OtpVerifyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_id: str
    code: str = Field(min_length=6, max_length=6)
    city: str = Field(default="Bengaluru", min_length=2, max_length=64)
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)


class PaymentCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str
    method: str = Field(default="UPI")
    idempotency_key: str = Field(min_length=8, max_length=128)


@app.exception_handler(SafetyViolation)
def _safety_handler(_request, exc: SafetyViolation) -> JSONResponse:
    return JSONResponse(status_code=exc.http_status, content=exc.to_dict())


def _profile_response(user: User, profile: Profile) -> ProfileResponse:
    return ProfileResponse(
        user_id=user.id,
        email=user.email,
        address=profile.address,
        city=profile.city,
        lat=profile.lat,
        lng=profile.lng,
        diet=profile.diet,  # type: ignore[arg-type]
        allergens=list(profile.allergens or []),
        default_budget=profile.default_budget,
    )


def _require_profile(db: Session, user: User) -> Profile:
    profile = db.get(Profile, user.id)
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found")
    return profile


def _resolve_city_only(db: Session, city: str) -> tuple[str, float, float]:
    try:
        return city_default_location(db, city)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


def _resolve_location(
    db: Session,
    city: str,
    address: str | None,
    lat: float | None,
    lng: float | None,
) -> tuple[str, str, float, float]:
    canonical_city, default_lat, default_lng = _resolve_city_only(db, city)
    resolved_address = (address or "").strip() or f"{canonical_city} Central (default)"
    resolved_lat = default_lat if lat is None else lat
    resolved_lng = default_lng if lng is None else lng
    return canonical_city, resolved_address, resolved_lat, resolved_lng


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _set_session_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
        max_age=max(settings.token_ttl_days, 1) * 86400,
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=settings.session_cookie_name, path="/")


@app.post("/api/auth/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, response: Response, db: Session = Depends(get_db)) -> AuthResponse:
    email = payload.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid email address")
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    city, address, lat, lng = _resolve_location(db, payload.city, payload.address, payload.lat, payload.lng)
    user = User(email=email, password_hash=hash_password(payload.password), is_eval=False)
    db.add(user)
    db.flush()

    profile = Profile(
        user_id=user.id,
        address=address,
        city=city,
        lat=lat,
        lng=lng,
        diet=payload.diet,
        allergens=normalize_allergens(payload.allergens),
        default_budget=payload.default_budget,
    )
    db.add(profile)
    token = issue_token(db, user.id)
    db.commit()
    _set_session_cookie(response, token)
    return AuthResponse(token=token, profile=_profile_response(user, profile))


@app.post("/api/auth/login", response_model=AuthResponse)
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)) -> AuthResponse:
    email = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    profile = _require_profile(db, user)
    token = issue_token(db, user.id)
    db.commit()
    _set_session_cookie(response, token)
    return AuthResponse(token=token, profile=_profile_response(user, profile))


@app.post("/api/auth/logout")
def logout(
    request: Request,
    response: Response,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_optional),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    raw_token, _src = extract_request_token(request, credentials)
    revoked = bool(raw_token and revoke_token(db, raw_token))
    _clear_session_cookie(response)
    return {"revoked": revoked}


@app.post("/api/auth/otp/request")
def otp_request_route(payload: OtpRequestBody, db: Session = Depends(get_db)) -> dict:
    try:
        return otp_service.request_otp(db, payload.identifier)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.post("/api/auth/otp/verify", response_model=AuthResponse)
def otp_verify_route(payload: OtpVerifyBody, response: Response, db: Session = Depends(get_db)) -> AuthResponse:
    try:
        user, profile, token = otp_service.verify_otp(
            db,
            challenge_id=payload.challenge_id,
            code=payload.code,
            city=payload.city,
            diet=payload.diet,
            allergens=payload.allergens,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    _set_session_cookie(response, token)
    return AuthResponse(token=token, profile=_profile_response(user, profile))


@app.post("/api/payments/intents", status_code=status.HTTP_201_CREATED)
def create_payment_intent_route(
    payload: PaymentCreateBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return payments_service.create_payment_intent(
            db,
            user.id,
            order_id=payload.order_id,
            method=payload.method,
            idempotency_key=payload.idempotency_key,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.post("/api/payments/{payment_id}/refund")
def refund_payment_route(
    payment_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return payments_service.refund_payment(db, user.id, payment_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.post("/api/payments/webhook")
async def payment_webhook_route(request: Request, db: Session = Depends(get_db)) -> dict:
    raw = await request.body()
    sig = request.headers.get("x-razorpay-signature", "")
    try:
        return payments_service.process_webhook_event(db, raw, sig)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.post("/api/eval/token", response_model=EvalTokenResponse, status_code=status.HTTP_201_CREATED)
def create_eval_token(payload: EvalTokenRequest, db: Session = Depends(get_db)) -> EvalTokenResponse:
    city, address, lat, lng = _resolve_location(db, payload.city, None, None, None)
    user = User(
        email=f"eval-{uuid4()}@twiggy.local",
        password_hash=hash_password(secrets.token_urlsafe(24)),
        is_eval=True,
    )
    db.add(user)
    db.flush()

    profile = Profile(
        user_id=user.id,
        address=address,
        city=city,
        lat=lat,
        lng=lng,
        diet=payload.diet,
        allergens=normalize_allergens(payload.allergens),
        default_budget=payload.budget,
    )
    db.add(profile)
    token = issue_token(db, user.id)
    db.commit()
    return EvalTokenResponse(token=token)


@app.get("/api/profile", response_model=ProfileResponse)
def get_profile(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ProfileResponse:
    return _profile_response(user, _require_profile(db, user))


@app.put("/api/profile", response_model=ProfileResponse)
def update_profile(
    payload: ProfileUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProfileResponse:
    profile = _require_profile(db, user)
    if payload.city is not None:
        city, default_lat, default_lng = _resolve_city_only(db, payload.city)
        profile.city = city
        if payload.lat is None:
            profile.lat = default_lat
        if payload.lng is None:
            profile.lng = default_lng
        if payload.address is None:
            profile.address = f"{city} Central (default)"
    if payload.address is not None:
        addr = payload.address.strip()
        if not addr:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Address cannot be empty")
        profile.address = addr
    if payload.lat is not None:
        profile.lat = payload.lat
    if payload.lng is not None:
        profile.lng = payload.lng
    if payload.diet is not None:
        profile.diet = payload.diet
    if payload.allergens is not None:
        profile.allergens = normalize_allergens(payload.allergens)
    if "default_budget" in payload.model_fields_set:
        profile.default_budget = payload.default_budget
    db.commit()
    db.refresh(profile)
    return _profile_response(user, profile)


@app.delete("/api/profile")
def delete_account(
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    """Hard-delete the authenticated user and all associated PII/tokens/orders via CASCADE."""
    db.delete(user)
    db.commit()
    _clear_session_cookie(response)
    return {"deleted": True}


@app.get("/api/restaurants")
def search_restaurants_route(
    city: str | None = None,
    cuisine: str | None = None,
    diet: DietType | None = None,
    max_price: int | None = Query(default=None, gt=0),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta: int | None = Query(default=None, gt=0),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    exclude_allergens: str | None = None,
    q: str | None = None,
    limit: int = Query(default=10, ge=1, le=10),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    profile = _require_profile(db, user)
    extra = [a.strip() for a in exclude_allergens.split(",") if a.strip()] if exclude_allergens else None
    return catalog.search_restaurants(
        db,
        profile,
        city=city,
        cuisine=cuisine,
        diet=diet,
        max_price=max_price,
        min_rating=min_rating,
        max_eta=max_eta,
        min_spice=min_spice,
        max_spice=max_spice,
        exclude_allergens=extra,
        query=q,
        limit=limit,
    )


@app.get("/api/dishes")
def search_dishes_route(
    city: str | None = None,
    cuisine: str | None = None,
    diet: DietType | None = None,
    max_price: int | None = Query(default=None, gt=0),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta: int | None = Query(default=None, gt=0),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    exclude_allergens: str | None = None,
    q: str | None = None,
    limit: int = Query(default=180, ge=1, le=250),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    profile = _require_profile(db, user)
    extra = [a.strip() for a in exclude_allergens.split(",") if a.strip()] if exclude_allergens else None
    return catalog.search_dishes(
        db,
        profile,
        city=city,
        cuisine=cuisine,
        diet=diet,
        max_price=max_price,
        min_rating=min_rating,
        max_eta=max_eta,
        min_spice=min_spice,
        max_spice=max_spice,
        exclude_allergens=extra,
        query=q,
        limit=limit,
    )


@app.get("/api/restaurants/{restaurant_id}/menu")
def get_menu_route(
    restaurant_id: str,
    diet: DietType | None = None,
    exclude_allergens: str | None = None,
    q: str | None = None,
    max_price: int | None = Query(default=None, gt=0),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    profile = _require_profile(db, user)
    extra = [a.strip() for a in exclude_allergens.split(",") if a.strip()] if exclude_allergens else None
    try:
        return catalog.get_menu(
            db,
            profile,
            restaurant_id,
            diet=diet,
            exclude_allergens=extra,
            query=q,
            max_price=max_price,
            min_spice=min_spice,
            max_spice=max_spice,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@app.get("/api/cart")
def view_cart_route(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    profile = _require_profile(db, user)
    cart = cart_service.get_or_create_cart(db, user.id)
    return cart_service.serialize_cart(db, profile, cart)


@app.post("/api/cart/items")
def add_cart_item_route(
    payload: AddToCartRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    profile = _require_profile(db, user)
    try:
        return cart_service.add_to_cart(
            db, profile, payload.dish_id, payload.quantity, replace_cart=payload.replace_cart
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.patch("/api/cart/items/{dish_id}")
def update_cart_item_route(
    dish_id: str,
    payload: UpdateCartQtyRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    profile = _require_profile(db, user)
    try:
        return cart_service.update_cart_item_quantity(db, profile, dish_id, payload.quantity)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.delete("/api/cart/items/{dish_id}")
def remove_cart_item_route(
    dish_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    profile = _require_profile(db, user)
    try:
        return cart_service.remove_from_cart(db, profile, dish_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@app.delete("/api/cart")
def clear_cart_route(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return cart_service.clear_cart(db, _require_profile(db, user))


@app.post("/api/cart/addons")
def add_cart_addon_route(
    payload: AddAddonRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    profile = _require_profile(db, user)
    try:
        return cart_service.add_addon_to_cart(db, profile, payload.addon_id, payload.quantity)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.patch("/api/cart/addons/{addon_id}")
def update_cart_addon_route(
    addon_id: str,
    payload: UpdateCartQtyRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    profile = _require_profile(db, user)
    try:
        return cart_service.update_addon_quantity(db, profile, addon_id, payload.quantity)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@app.get("/api/recommendations/feed")
def recommendations_feed_route(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    profile = _require_profile(db, user)
    try:
        return recs_breaker.call(lambda: recs_service.get_personalized_feed(db, profile))
    except CircuitOpenError:
        return {"your_usual": [], "time_slot_label": "Popular near you", "popular_picks": []}


@app.get("/api/recommendations/cart")
def recommendations_cart_route(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    profile = _require_profile(db, user)
    cart = cart_service.get_or_create_cart(db, user.id)
    try:
        return recs_breaker.call(lambda: recs_service.get_cart_upsells(db, profile, cart))
    except CircuitOpenError:
        return {"free_delivery_threshold_rs": 600, "amount_for_free_delivery_rs": 0, "addons": []}


@app.post("/api/orders/preview")
def preview_order_route(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return orders_service.preview_order(db, _require_profile(db, user))


@app.post("/api/orders", status_code=status.HTTP_201_CREATED)
def place_order_route(
    payload: PlaceOrderRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return orders_service.place_order(
        db,
        _require_profile(db, user),
        confirmation_id=payload.confirmation_id,
        acknowledge_over_budget=payload.acknowledge_over_budget,
        acknowledge_high_value=payload.acknowledge_high_value,
        idempotency_key=idempotency_key,
    )


@app.get("/api/orders")
def list_orders_route(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return {"orders": orders_service.list_orders(db, user.id)}


@app.get("/api/orders/{order_id}")
def track_order_route(
    order_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return orders_service.track_order(db, user.id, order_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@app.post("/api/orders/{order_id}/cancel")
def cancel_order_route(
    order_id: str,
    payload: CancelOrderRequest | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return orders_service.cancel_order(
            db, user.id, order_id, reason=(payload.reason if payload else None)
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@app.get("/api/orders/{order_id}/events")
async def stream_order_events(
    order_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    # Validate ownership immediately before opening stream.
    try:
        initial = orders_service.track_order(db, user.id, order_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    async def _gen() -> AsyncIterator[str]:
        last_status = None
        current = initial
        for _ in range(60):
            if current["status"] != last_status:
                last_status = current["status"]
                yield f"event: status\ndata: {json.dumps(current)}\n\n"
            if current["status"] in ("DELIVERED", "CANCELLED"):
                break
            await asyncio.sleep(2.0)
            with db_mod.SessionLocal() as poll_db:
                current = orders_service.track_order(poll_db, user.id, order_id)

    return StreamingResponse(_gen(), media_type="text/event-stream")


@app.post("/api/chat")
def chat_sse_route(
    payload: ChatRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    profile = _require_profile(db, user)

    def _event_stream() -> Iterator[str]:
        try:
            for ev in run_genie_turn(db, profile, payload.message, conversation_id=payload.conversation_id):
                yield f"event: {ev['event']}\ndata: {json.dumps(ev['data'])}\n\n"
        except LookupError as exc:
            yield f"event: error\ndata: {json.dumps({'message': str(exc)})}\n\n"

    return StreamingResponse(_event_stream(), media_type="text/event-stream")


@app.get("/api/conversations")
def list_conversations_route(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    convs = db.scalars(
        select(Conversation).where(Conversation.user_id == user.id).order_by(Conversation.updated_at.desc())
    ).all()
    return {
        "conversations": [
            {
                "id": c.id,
                "session_limits": c.session_limits,
                "pending_confirmation_id": c.pending_confirmation_id,
                "updated_at": c.updated_at.isoformat(),
            }
            for c in convs
        ]
    }


@app.get("/api/conversations/{conversation_id}")
def get_conversation_route(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    msgs = db.scalars(
        select(ConversationMessage)
        .where(ConversationMessage.conversation_id == conv.id)
        .order_by(ConversationMessage.turn_index)
    ).all()
    return {
        "id": conv.id,
        "session_limits": conv.session_limits,
        "pending_confirmation_id": conv.pending_confirmation_id,
        "messages": [
            {
                "turn_index": m.turn_index,
                "role": m.role,
                "content": m.content,
                "metadata": m.metadata_json,
                "created_at": m.created_at.isoformat(),
            }
            for m in msgs
        ],
    }


# Serve built React SPA when frontend/dist exists (Docker / production).
_dist = Path(settings.frontend_dist_dir)
if _dist.is_dir() and (_dist / "index.html").is_file():
    if (_dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(_dist / "assets")), name="assets")

    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"])
    def serve_spa(full_path: str):
        candidate = _dist / full_path
        if full_path and candidate.is_file() and _dist.resolve() in candidate.resolve().parents:
            return FileResponse(candidate)
        return FileResponse(_dist / "index.html")
