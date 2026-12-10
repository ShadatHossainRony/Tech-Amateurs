"""Request validation -> exact 400 error codes (PS §7, §8.4; check order: design decision D8).

A 400 changes no state, so everything here is a pure check against the request and, for
UNKNOWN_SESSION / UNKNOWN_ACCOUNT, the sessions that already exist.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from app.constants import AGE_BANDS, ENTRY_MODES, EVENT_TYPES, MONEY, RAILS, SEGMENTS, VERDICTS
from app.timeutil import parse_date, parse_ts


class ApiError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


def _missing() -> ApiError:
    return ApiError(400, "MISSING_FIELD")


def _invalid() -> ApiError:
    return ApiError(400, "INVALID_FIELD")


# ---- value checks -------------------------------------------------------------------------

def is_int(v: Any) -> bool:
    """JSON integer. Booleans are not numbers (RL §1.4)."""
    return isinstance(v, int) and not isinstance(v, bool)


Check = Callable[[Any], bool]

STR: Check = lambda v: isinstance(v, str)
INT: Check = is_int
BOOL: Check = lambda v: isinstance(v, bool)
TS: Check = lambda v: parse_ts(v) is not None
DATE: Check = lambda v: parse_date(v) is not None
AMOUNT: Check = lambda v: is_int(v) and v > 0
DICT: Check = lambda v: isinstance(v, dict)


def enum(values: frozenset[str]) -> Check:
    return lambda v: isinstance(v, str) and v in values


class Obj:
    """A nested block whose listed fields are all required."""
    def __init__(self, fields: dict[str, Any]):
        self.fields = fields


class ListOf:
    def __init__(self, item: Any):
        self.item = item


class Nullable:
    """Key must be present; value may be null (e.g. counterparty.first_seen)."""
    def __init__(self, check: Check):
        self.check = check


class Optional:
    """May be absent or null (memo)."""
    def __init__(self, check: Check):
        self.check = check


CUSTOMER = Obj({
    "id": STR, "segment": enum(SEGMENTS), "age_band": enum(AGE_BANDS),
    "account_age_days": INT, "last_active_days": INT, "avg_monthly_out": INT, "home_geo": STR,
})
COUNTERPARTY = Obj({"account_id": STR, "bank": STR, "name": STR, "first_seen": Nullable(DATE)})
BENEFICIARY = Obj({"account_id": STR, "bank": STR, "name": STR})
MERCHANT = Obj({"id": STR, "category": STR, "country": STR})
ACCOUNT = Obj({"account_id": STR, "customer_id": STR, "balance": INT})
CONFIG = Obj({
    "night_start": TS, "night_end": TS, "hold_capacity_per_hour": INT, "gap_timeout_ms": INT,
    "accounts": ListOf(ACCOUNT), "rules": DICT,
})

TYPE_FIELDS: dict[str, dict[str, Any]] = {
    "SESSION_START": {"config": CONFIG},
    "RULES_UPDATE": {"rules": DICT},
    "SESSION_END": {},
    "ANALYST_VERDICT": {"ref_seq": INT, "verdict": enum(VERDICTS)},
    "LOGIN": {"customer": CUSTOMER, "device_id": STR, "geo": STR, "success": BOOL},
    "DEVICE_CHANGE": {"customer": CUSTOMER, "old_device_id": STR, "new_device_id": STR},
    "SIM_SWAP": {"customer": CUSTOMER},
    "PASSWORD_RESET": {"customer": CUSTOMER, "device_id": STR, "method": STR},
    "BENEFICIARY_ADD": {"customer": CUSTOMER, "beneficiary": BENEFICIARY},
    "SALARY_CREDIT": {"customer": CUSTOMER, "account_id": STR, "amount": AMOUNT, "source": STR},
    "REMITTANCE_IN": {"customer": CUSTOMER, "account_id": STR, "amount": AMOUNT, "source_country": STR},
    "TRANSFER": {
        "customer": CUSTOMER, "account_id": STR, "amount": AMOUNT, "rail": enum(RAILS),
        "device_id": STR, "geo": STR, "counterparty": COUNTERPARTY, "memo": Optional(STR),
    },
    "MFS_CASHOUT": {
        "customer": CUSTOMER, "account_id": STR, "amount": AMOUNT, "agent_id": STR, "geo": STR,
        "memo": Optional(STR),
    },
    "CARD_TXN": {
        "customer": CUSTOMER, "account_id": STR, "amount": AMOUNT, "card_id": STR,
        "merchant": MERCHANT, "entry_mode": enum(ENTRY_MODES),
    },
    "BILL_PAY": {"customer": CUSTOMER, "account_id": STR, "amount": AMOUNT, "biller_category": STR},
}


def _check_value(value: Any, rule: Any) -> None:
    """`value` is present and not null here."""
    if isinstance(rule, Obj):
        if not isinstance(value, dict):
            raise _invalid()
        _check_fields(value, rule.fields)
    elif isinstance(rule, ListOf):
        if not isinstance(value, list):
            raise _invalid()
        for item in value:
            if item is None:
                raise _missing()
            _check_value(item, rule.item)
    elif not rule(value):
        raise _invalid()


def _check_fields(obj: dict, spec: dict[str, Any]) -> None:
    for name, rule in spec.items():
        value = obj.get(name)
        if isinstance(rule, Optional):
            if value is not None and not rule.check(value):
                raise _invalid()
            continue
        if isinstance(rule, Nullable):
            if name not in obj:
                raise _missing()
            if value is not None and not rule.check(value):
                raise _invalid()
            continue
        if value is None:
            raise _missing()
        _check_value(value, rule)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"invalid JSON constant {name}")


def parse_body(body: bytes) -> dict:
    try:
        obj = json.loads(body, parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise ApiError(400, "MALFORMED_JSON") from None
    if not isinstance(obj, dict):
        raise ApiError(400, "MALFORMED_JSON")
    try:                                   # e.g. "\ud800": valid JSON syntax but not valid Unicode text (VAL-01)
        json.dumps(obj, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise ApiError(400, "MALFORMED_JSON") from None
    return obj


def validate(body: bytes, sessions: Mapping[str, Any]) -> dict:
    """Return the parsed event or raise ApiError. `sessions` maps session_id -> Session."""
    ev = parse_body(body)

    for name in ("session_id", "seq", "type", "ts", "received_at"):
        if ev.get(name) is None:
            raise _missing()
    if not isinstance(ev["session_id"], str) or not isinstance(ev["type"], str):
        raise _invalid()
    if not is_int(ev["seq"]) or ev["seq"] < 1:
        raise _invalid()
    ts, received = parse_ts(ev["ts"]), parse_ts(ev["received_at"])
    if ts is None or received is None or received < ts:
        raise _invalid()
    if ev["type"] not in EVENT_TYPES:
        raise ApiError(400, "UNKNOWN_TYPE")

    session = sessions.get(ev["session_id"])
    if ev["type"] != "SESSION_START" and session is None:
        raise ApiError(400, "UNKNOWN_SESSION")

    _check_fields(ev, TYPE_FIELDS[ev["type"]])

    if ev["type"] in MONEY:
        accounts = session.ledger.accounts
        if ev["account_id"] not in accounts:
            raise ApiError(400, "UNKNOWN_ACCOUNT")
        if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL" \
                and ev["counterparty"]["account_id"] not in accounts:
            raise ApiError(400, "UNKNOWN_ACCOUNT")
    return ev
