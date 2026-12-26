"""Production resilience primitives: Circuit Breaker and priority-based Load Shedding."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Lock
from typing import TypeVar

T = TypeVar("T")


class CircuitOpenError(RuntimeError):
    """Raised when a circuit breaker is OPEN and failing fast."""


@dataclass
class CircuitBreaker:
    """Thread-safe 3-state circuit breaker (CLOSED -> OPEN -> HALF_OPEN)."""

    name: str
    failure_threshold: int = 3
    recovery_seconds: float = 30.0
    _failures: int = 0
    _opened_at: float | None = None
    _lock: Lock = field(default_factory=Lock, repr=False)

    @property
    def state(self) -> str:
        with self._lock:
            if self._opened_at is None:
                return "CLOSED"
            if (time.monotonic() - self._opened_at) >= self.recovery_seconds:
                return "HALF_OPEN"
            return "OPEN"

    def allow_request(self) -> bool:
        return self.state != "OPEN"

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_at = None

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self.failure_threshold:
                self._opened_at = time.monotonic()

    def reset(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_at = None

    def call(self, fn: Callable[[], T]) -> T:
        if not self.allow_request():
            raise CircuitOpenError(f"Circuit '{self.name}' is OPEN; failing fast.")
        try:
            result = fn()
        except Exception:
            self.record_failure()
            raise
        self.record_success()
        return result


# Shared breakers for optional/external subsystems.
recs_breaker = CircuitBreaker(name="recommendations", failure_threshold=3, recovery_seconds=20.0)
llm_breaker = CircuitBreaker(name="llm", failure_threshold=3, recovery_seconds=30.0)
