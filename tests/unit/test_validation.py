"""Every 400 code (PS §8.4)."""

import json
from types import SimpleNamespace

import pytest

from app.validation import ApiError, validate
from tests.unit.helpers import cashout, card, login, salary, start, transfer, verdict

SESSIONS = {"S": SimpleNamespace(ledger=SimpleNamespace(accounts={"A-1": object(), "A-2": object()}))}


def code(ev_or_raw) -> str | None:
    raw = ev_or_raw if isinstance(ev_or_raw, bytes) else json.dumps(ev_or_raw).encode()
    try:
        validate(raw, SESSIONS)
    except ApiError as err:
        return err.code
    return None


def test_valid_events_pass():
    for ev in (transfer("S", 2, 1, 100), login("S", 3, 2), cashout("S", 4, 3, 50), card("S", 5, 4, 10),
               salary("S", 6, 5, 9), verdict("S", 7, 6, 2, "FRAUD"), start("NEW")):
        assert code(ev) is None, ev["type"]


@pytest.mark.parametrize("raw", [b"not json", b"[1, 2]", b'"str"', b'{"a": NaN}', b"", b"\xff\xfe"])
def test_malformed_json(raw):
    assert code(raw) == "MALFORMED_JSON"


def test_missing_fields():
    ev = transfer("S", 2, 1, 100)
    for name in ("session_id", "seq", "type", "ts", "received_at", "amount", "customer", "counterparty", "rail"):
        bad = dict(ev)
        del bad[name]
        assert code(bad) == "MISSING_FIELD", name
    assert code({**ev, "amount": None}) == "MISSING_FIELD"
    cp = dict(ev["counterparty"])
    del cp["first_seen"]                                   # the key itself is required
    assert code({**ev, "counterparty": cp}) == "MISSING_FIELD"
    cust = dict(ev["customer"])
    del cust["home_geo"]
    assert code({**ev, "customer": cust}) == "MISSING_FIELD"


def test_optional_and_nullable_fields():
    ev = transfer("S", 2, 1, 100)
    assert code({**ev, "memo": None}) is None
    assert code({**ev, "memo": "invest bonus"}) is None
    assert code({**ev, "counterparty": {**ev["counterparty"], "first_seen": "2026-01-31"}}) is None


@pytest.mark.parametrize("field,value", [
    ("amount", 0), ("amount", -5), ("amount", 1.5), ("amount", True), ("amount", "100"),
    ("rail", "SWIFT"), ("seq", "2"), ("seq", True), ("seq", 0),
    ("ts", "2026-12-10T22:31:00Z"), ("ts", "2026-02-30T10:00:00+06:00"), ("ts", "2026-12-10 22:31:00+06:00"),
    ("memo", 5), ("geo", 7), ("customer", "C-1"),
])
def test_invalid_fields(field, value):
    ev = transfer("S", 2, 1, 100)
    ev[field] = value
    if field == "ts":
        ev["received_at"] = "2026-12-10T23:59:00+06:00"
    assert code(ev) == "INVALID_FIELD"


def test_invalid_nested_and_enums():
    ev = transfer("S", 2, 1, 100)
    assert code({**ev, "customer": {**ev["customer"], "segment": "VIP"}}) == "INVALID_FIELD"
    assert code({**ev, "customer": {**ev["customer"], "age_band": "60"}}) == "INVALID_FIELD"
    assert code({**ev, "counterparty": {**ev["counterparty"], "first_seen": "yesterday"}}) == "INVALID_FIELD"
    assert code({**card("S", 2, 1, 5), "entry_mode": "ATM"}) == "INVALID_FIELD"
    assert code({**verdict("S", 2, 1, 1, "FRAUD"), "verdict": "MAYBE"}) == "INVALID_FIELD"
    assert code({**login("S", 2, 1), "success": "false"}) == "INVALID_FIELD"
    assert code({**ev, "received_at": "2026-12-10T22:00:00+06:00"}) == "INVALID_FIELD"   # before ts


def test_unknown_type_session_account():
    assert code({**transfer("S", 2, 1, 100), "type": "WIRE"}) == "UNKNOWN_TYPE"
    assert code(transfer("NOPE", 2, 1, 100)) == "UNKNOWN_SESSION"
    assert code(transfer("S", 2, 1, 100, account="A-404")) == "UNKNOWN_ACCOUNT"
    assert code(transfer("S", 2, 1, 100, rail="INTERNAL", payee="A-404")) == "UNKNOWN_ACCOUNT"
    assert code(transfer("S", 2, 1, 100, rail="INTERNAL", payee="A-2")) is None
    assert code(transfer("S", 2, 1, 100, rail="NPSB", payee="X-404")) is None


def test_extra_fields_are_ignored():
    assert code({**transfer("S", 2, 1, 100), "something_new": [1, 2]}) is None
