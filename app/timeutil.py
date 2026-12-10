"""Strict timestamp handling. All times are Dhaka time (UTC+06:00), whole seconds."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

DHAKA = timezone(timedelta(hours=6))

_TS = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})\+06:00")
_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")


def parse_ts(value: object) -> int | None:
    """'YYYY-MM-DDTHH:MM:SS+06:00' -> epoch seconds, or None if malformed (PS §7.2)."""
    if not isinstance(value, str):
        return None
    m = _TS.fullmatch(value)
    if not m:
        return None
    try:
        dt = datetime(*(int(g) for g in m.groups()), tzinfo=DHAKA)
    except ValueError:
        return None
    return int(dt.timestamp())


def parse_date(value: object) -> date | None:
    """'YYYY-MM-DD' -> date, or None if malformed."""
    if not isinstance(value, str):
        return None
    m = _DATE.fullmatch(value)
    if not m:
        return None
    try:
        return date(*(int(g) for g in m.groups()))
    except ValueError:
        return None


def dhaka(t: int) -> datetime:
    return datetime.fromtimestamp(t, DHAKA)


def dhaka_hour(t: int) -> int:
    return dhaka(t).hour


def hour_key(t: int) -> str:
    """The Dhaka clock hour an event happened in, e.g. '2026-12-10T23' (hold capacity bucket)."""
    return dhaka(t).strftime("%Y-%m-%dT%H")


def dhaka_date(t: int) -> date:
    return dhaka(t).date()
