"""Minimal in-memory sliding-window rate limiter and security headers middleware."""

import time
from collections import defaultdict, deque
from threading import Lock

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.config import settings

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": (
        "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
        "script-src 'self'; style-src 'self'; img-src 'self' data: https:; "
        "font-src 'self'; connect-src 'self'"
    ),
}

# Route prefix -> (max requests, window seconds)
RATE_LIMIT_RULES: list[tuple[str, int, int]] = [
    ("/api/auth/", 30, 60),
    ("/api/eval/token", 60, 60),
    ("/api/chat", 20, 60),
    ("/api/", 180, 60),
]


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        # Skip strict CSP on Swagger docs UI so /docs still renders its CDN assets cleanly.
        skip_csp = request.url.path in ("/docs", "/redoc", "/openapi.json")
        for key, value in SECURITY_HEADERS.items():
            if key == "Content-Security-Policy" and skip_csp:
                continue
            response.headers.setdefault(key, value)
        return response


_SHARED_HITS: dict[tuple[str, str], deque[float]] = defaultdict(deque)
_SHARED_LOCK = Lock()
_INFLIGHT_SHEDDABLE = 0
_INFLIGHT_LOCK = Lock()
SHEDDABLE_PREFIXES = ("/api/recommendations", "/api/restaurants")


def reset_rate_limits() -> None:
    global _INFLIGHT_SHEDDABLE
    with _SHARED_LOCK:
        _SHARED_HITS.clear()
    with _INFLIGHT_LOCK:
        _INFLIGHT_SHEDDABLE = 0


def _is_sheddable(path: str) -> bool:
    return any(path.startswith(p) for p in SHEDDABLE_PREFIXES)


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app) -> None:
        super().__init__(app)

    async def dispatch(self, request: Request, call_next) -> Response:
        global _INFLIGHT_SHEDDABLE
        if request.url.path == "/api/health":
            return await call_next(request)

        # Priority load shedding: protect Checkout/Payments by shedding heavy discovery/recs under overload.
        sheddable = _is_sheddable(request.url.path)
        if sheddable:
            with _INFLIGHT_LOCK:
                if _INFLIGHT_SHEDDABLE >= settings.max_inflight_sheddable:
                    return JSONResponse(
                        status_code=503,
                        content={
                            "error_code": "LOAD_SHED",
                            "message": "High traffic right now; checkout remains available.",
                        },
                        headers={"Retry-After": "2"},
                    )
                _INFLIGHT_SHEDDABLE += 1

        try:
            if settings.rate_limit_enabled:
                matched = next((r for r in RATE_LIMIT_RULES if request.url.path.startswith(r[0])), None)
                if matched is not None:
                    prefix, max_req, window_s = matched
                    client_ip = request.client.host if request.client else "unknown"
                    now = time.monotonic()
                    cutoff = now - window_s
                    key = (prefix, client_ip)

                    with _SHARED_LOCK:
                        bucket = _SHARED_HITS[key]
                        while bucket and bucket[0] <= cutoff:
                            bucket.popleft()
                        if len(bucket) >= max_req:
                            return JSONResponse(
                                status_code=429,
                                content={
                                    "error_code": "RATE_LIMITED",
                                    "message": "Too many requests. Please slow down.",
                                },
                                headers={"Retry-After": str(window_s)},
                            )
                        bucket.append(now)

            return await call_next(request)
        finally:
            if sheddable:
                with _INFLIGHT_LOCK:
                    _INFLIGHT_SHEDDABLE = max(0, _INFLIGHT_SHEDDABLE - 1)
