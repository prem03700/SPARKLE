"""UTC clock helpers. All persisted timestamps are fixed-width ISO-8601 UTC strings so that
lexicographic comparison in SQL is equivalent to chronological comparison."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

Clock = Callable[[], datetime]


def utcnow() -> datetime:
    return datetime.now(UTC)


def iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("naive datetimes are not accepted; use timezone-aware UTC")
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def now_iso(clock: Clock = utcnow) -> str:
    return iso(clock())


def parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("timestamp must carry a UTC offset")
    return parsed.astimezone(UTC)


def plus_days(moment: datetime, days: float) -> datetime:
    return moment + timedelta(days=days)
