"""Injectable clock and Asia/Kolkata opening-hours helper."""

from contextlib import contextmanager
from datetime import datetime, time, UTC
from collections.abc import Iterator
from zoneinfo import ZoneInfo

from app.config import settings

IST = ZoneInfo("Asia/Kolkata")
_override_utc: datetime | None = None


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def get_now() -> datetime:
    if _override_utc is not None:
        return _override_utc
    if settings.fixed_clock_iso:
        return _ensure_utc(datetime.fromisoformat(settings.fixed_clock_iso))
    return datetime.now(UTC)


def set_fixed_clock(dt: datetime | None) -> None:
    global _override_utc
    _override_utc = None if dt is None else _ensure_utc(dt)


@contextmanager
def frozen_clock(dt: datetime) -> Iterator[None]:
    prev = _override_utc
    set_fixed_clock(dt)
    try:
        yield
    finally:
        set_fixed_clock(prev)


def _parse_hhmm(raw: str) -> time:
    h_str, m_str = raw.strip().split(":")
    h, m = int(h_str), int(m_str)
    if h == 24 and m == 0:
        return time(23, 59, 59)
    return time(h, m)


def is_within_open_hours(open_hours: str, dt_ist: datetime) -> bool:
    """Return True if dt_ist falls inside HH:MM-HH:MM (supports midnight wrap)."""
    if "-" not in open_hours:
        return False
    start_s, end_s = open_hours.split("-", 1)
    start = _parse_hhmm(start_s)
    end = _parse_hhmm(end_s)
    current = dt_ist.time()
    if start <= end:
        return start <= current < end
    # Crosses midnight, e.g. 18:00-02:00.
    return current >= start or current < end


def is_restaurant_open_now(is_open: bool, open_hours: str, now_utc: datetime | None = None) -> bool:
    if not is_open:
        return False
    dt_ist = _ensure_utc(now_utc or get_now()).astimezone(IST)
    return is_within_open_hours(open_hours, dt_ist)
