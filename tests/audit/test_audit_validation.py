"""Audit: validation and API contract (PS §7, §8.4). Expected values derived from the spec only."""

from __future__ import annotations

import asyncio
import copy
import json
import time
import uuid

import pytest

from tests.unit.helpers import (beneficiary_add, card, cashout, customer, env, login, ruleset, salary, sim_swap,
                                start, transfer, ts, verdict)

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def sid() -> str:
    return "AUD-VAL-" + uuid.uuid4().hex[:10]


async def raw(client, body: bytes, headers: dict | None = None):
    r = await client.post("/decide", content=body, headers=headers or {"content-type": "application/json"})
    try:
        b = r.json()
    except Exception:
        b = r.text
    return r.status_code, b


async def send(client, ev: dict):
    return await raw(client, json.dumps(ev).encode())


async def started(client, s: str, **kw) -> None:
    st, b = await send(client, start(s, **kw))
    assert (st, b) == (200, ACK)


def err(code: str):
    return (400, {"error": code})


# ---- spec-derived builders (PS §7.3) -------------------------------------------------------

def build(typ: str, s: str, seq: int = 2) -> dict:
    m = seq
    if typ == "SESSION_START":
        return start(s)
    if typ == "RULES_UPDATE":
        return env(s, seq, typ, m, rules=ruleset())
    if typ == "SESSION_END":
        return env(s, seq, typ, m)
    if typ == "ANALYST_VERDICT":
        return verdict(s, seq, m, 1, "LEGIT")
    if typ == "LOGIN":
        return login(s, seq, m, success=True)
    if typ == "DEVICE_CHANGE":
        return env(s, seq, typ, m, customer=customer(), old_device_id="D-1", new_device_id="D-2")
    if typ == "SIM_SWAP":
        return sim_swap(s, seq, m)
    if typ == "PASSWORD_RESET":
        return env(s, seq, typ, m, customer=customer(), device_id="D-1", method="SMS_OTP")
    if typ == "BENEFICIARY_ADD":
        return beneficiary_add(s, seq, m, "X-5")
    if typ == "SALARY_CREDIT":
        return salary(s, seq, m, 5000)
    if typ == "REMITTANCE_IN":
        return env(s, seq, typ, m, customer=customer(), account_id="A-1", amount=5000, source_country="AE")
    if typ == "TRANSFER":
        return transfer(s, seq, m, 1000, memo="rent")
    if typ == "MFS_CASHOUT":
        return cashout(s, seq, m, 1000)
    if typ == "CARD_TXN":
        return card(s, seq, m, 1000)
    if typ == "BILL_PAY":
        return env(s, seq, typ, m, customer=customer(), account_id="A-1", amount=1000, biller_category="ELECTRICITY")
    raise AssertionError(typ)


REQUIRED = {  # PS §7.3 (memo optional)
    "SESSION_START": ["config"],
    "RULES_UPDATE": ["rules"],
    "SESSION_END": [],
    "ANALYST_VERDICT": ["ref_seq", "verdict"],
    "LOGIN": ["customer", "device_id", "geo", "success"],
    "DEVICE_CHANGE": ["customer", "old_device_id", "new_device_id"],
    "SIM_SWAP": ["customer"],
    "PASSWORD_RESET": ["customer", "device_id", "method"],
    "BENEFICIARY_ADD": ["customer", "beneficiary"],
    "SALARY_CREDIT": ["customer", "account_id", "amount", "source"],
    "REMITTANCE_IN": ["customer", "account_id", "amount", "source_country"],
    "TRANSFER": ["customer", "account_id", "amount", "rail", "device_id", "geo", "counterparty"],
    "MFS_CASHOUT": ["customer", "account_id", "amount", "agent_id", "geo"],
    "CARD_TXN": ["customer", "account_id", "amount", "card_id", "merchant", "entry_mode"],
    "BILL_PAY": ["customer", "account_id", "amount", "biller_category"],
}
ENVELOPE = ["session_id", "seq", "type", "ts", "received_at"]
CUSTOMER_F = ["id", "segment", "age_band", "account_age_days", "last_active_days", "avg_monthly_out", "home_geo"]
NESTED = (
    [("TRANSFER", ("customer", f)) for f in CUSTOMER_F]
    + [("LOGIN", ("customer", f)) for f in CUSTOMER_F[:2]]
    + [("TRANSFER", ("counterparty", f)) for f in ["account_id", "bank", "name", "first_seen"]]
    + [("CARD_TXN", ("merchant", f)) for f in ["id", "category", "country"]]
    + [("BENEFICIARY_ADD", ("beneficiary", f)) for f in ["account_id", "bank", "name"]]
    + [("SESSION_START", ("config", f)) for f in
       ["night_start", "night_end", "hold_capacity_per_hour", "gap_timeout_ms", "accounts", "rules"]]
    + [("SESSION_START", ("config", "accounts", 0, f)) for f in ["account_id", "customer_id", "balance"]]
)


def _parent(ev, path):
    obj = ev
    for k in path[:-1]:
        obj = obj[k]
    return obj


def delete(ev, path):
    del _parent(ev, path)[path[-1]]


def setp(ev, path, value):
    _parent(ev, path)[path[-1]] = value


async def prepare(client, typ: str) -> dict:
    s = sid()
    if typ != "SESSION_START":
        await started(client, s)
    return build(typ, s)


# ---- MALFORMED_JSON ------------------------------------------------------------------------

MALFORMED = {
    "empty": b"",
    "whitespace": b"   ",
    "truncated": b'{"session_id": "S", "seq": 2',
    "open_brace": b"{",
    "array": b"[]",
    "array_of_obj": b'[{"session_id": "S"}]',
    "string": b'"hello"',
    "number": b"42",
    "null": b"null",
    "true": b"true",
    "nan_value": b'{"session_id": "S", "seq": NaN}',
    "infinity": b'{"session_id": "S", "seq": Infinity}',
    "neg_infinity": b'{"session_id": "S", "seq": -Infinity}',
    "single_quotes": b"{'session_id': 'S'}",
    "trailing_comma": b'{"session_id": "S",}',
    "trailing_garbage": b'{"session_id": "S"} x',
    "two_objects": b"{}{}",
    "invalid_utf8": b'{"session_id": "\xff\xfe\xfd"}',
    "lone_continuation": b'{"session_id": "\x80"}',
    "deep_nesting": b"[" * 100000 + b"]" * 100000,
}


@pytest.mark.parametrize("name", list(MALFORMED))
async def test_malformed_json(client, name):
    assert await raw(client, MALFORMED[name]) == err("MALFORMED_JSON")


async def test_malformed_nan_amount_in_full_event(client):
    s = sid()
    await started(client, s)
    body = json.dumps(transfer(s, 2, 2, 1000)).replace('"amount": 1000', '"amount": NaN').encode()
    assert b"NaN" in body
    assert await raw(client, body) == err("MALFORMED_JSON")


async def test_malformed_json_does_not_need_content_type(client):
    assert await raw(client, b"{", headers={"content-type": "text/plain"}) == err("MALFORMED_JSON")


# ---- MISSING_FIELD -------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["absent", "null"])
@pytest.mark.parametrize("field", ENVELOPE)
async def test_missing_envelope(client, field, mode):
    ev = await prepare(client, "TRANSFER")
    delete(ev, (field,)) if mode == "absent" else setp(ev, (field,), None)
    assert await send(client, ev) == err("MISSING_FIELD")


@pytest.mark.parametrize("mode", ["absent", "null"])
@pytest.mark.parametrize("typ,field", [(t, f) for t, fs in REQUIRED.items() for f in fs])
async def test_missing_type_field(client, typ, field, mode):
    ev = await prepare(client, typ)
    delete(ev, (field,)) if mode == "absent" else setp(ev, (field,), None)
    assert await send(client, ev) == err("MISSING_FIELD")


@pytest.mark.parametrize("mode", ["absent", "null"])
@pytest.mark.parametrize("typ,path", NESTED, ids=["-".join(map(str, (t,) + p)) for t, p in NESTED])
async def test_missing_nested_field(client, typ, path, mode):
    ev = await prepare(client, typ)
    if path == ("counterparty", "first_seen") and mode == "null":
        setp(ev, path, None)  # null first_seen is valid: the key is present
        st, b = await send(client, ev)
        assert st == 200 and b["decision"] in ("APPROVE", "HOLD", "DECLINE")
        return
    delete(ev, path) if mode == "absent" else setp(ev, path, None)
    assert await send(client, ev) == err("MISSING_FIELD")


async def test_missing_field_session_start_seq1_without_config_creates_no_session(client):
    s = sid()
    ev = start(s)
    del ev["config"]
    assert await send(client, ev) == err("MISSING_FIELD")
    # the failed start did not create the night
    assert await send(client, transfer(s, 2, 2, 1000)) == err("UNKNOWN_SESSION")
    await started(client, s)  # a corrected start still works


# ---- INVALID_FIELD -------------------------------------------------------------------------

BAD_TS = {
    "Z": "2026-12-10T22:32:00Z",
    "utc_offset": "2026-12-10T22:32:00+00:00",
    "plus0500": "2026-12-10T22:32:00+05:00",
    "fractional": "2026-12-10T22:32:00.000+06:00",
    "no_seconds": "2026-12-10T22:32+06:00",
    "no_colon_offset": "2026-12-10T22:32:00+0600",
    "no_offset": "2026-12-10T22:32:00",
    "space": "2026-12-10 22:32:00+06:00",
    "lower_t": "2026-12-10t22:32:00+06:00",
    "feb30": "2026-02-30T22:32:00+06:00",
    "month13": "2026-13-10T22:32:00+06:00",
    "hour25": "2026-12-10T25:32:00+06:00",
    "leap_second": "2026-12-10T23:59:60+06:00",
    "date_only": "2026-12-10",
    "empty": "",
    "epoch_int": 1796920320,
    "garbage": "yesterday",
}


@pytest.mark.parametrize("field", ["ts", "received_at"])
@pytest.mark.parametrize("name", list(BAD_TS))
async def test_invalid_envelope_timestamp(client, field, name):
    ev = await prepare(client, "TRANSFER")
    ev[field] = BAD_TS[name]
    assert await send(client, ev) == err("INVALID_FIELD")


INVALID_CASES = [
    # envelope
    ("TRANSFER", ("session_id",), 123),
    ("TRANSFER", ("seq",), 0),
    ("TRANSFER", ("seq",), -1),
    ("TRANSFER", ("seq",), 2.5),
    ("TRANSFER", ("seq",), 2.0),
    ("TRANSFER", ("seq",), True),
    ("TRANSFER", ("seq",), "2"),
    ("TRANSFER", ("type",), 7),
    ("TRANSFER", ("type",), ["TRANSFER"]),
    # amounts
    ("TRANSFER", ("amount",), 0),
    ("TRANSFER", ("amount",), -5),
    ("TRANSFER", ("amount",), 100.5),
    ("TRANSFER", ("amount",), 1000.0),
    ("TRANSFER", ("amount",), True),
    ("TRANSFER", ("amount",), "1000"),
    ("SALARY_CREDIT", ("amount",), 0),
    ("SALARY_CREDIT", ("amount",), -1),
    ("REMITTANCE_IN", ("amount",), 5.5),
    ("MFS_CASHOUT", ("amount",), False),
    ("CARD_TXN", ("amount",), "5"),
    ("BILL_PAY", ("amount",), 0),
    # enums
    ("TRANSFER", ("rail",), "SWIFT"),
    ("TRANSFER", ("rail",), "npsb"),
    ("TRANSFER", ("rail",), ""),
    ("TRANSFER", ("customer", "segment"), "STUDENTS"),
    ("TRANSFER", ("customer", "segment"), "salaried"),
    ("TRANSFER", ("customer", "age_band"), "60-"),
    ("TRANSFER", ("customer", "age_band"), "61+"),
    ("CARD_TXN", ("entry_mode",), "CHIP"),
    ("CARD_TXN", ("entry_mode",), "online"),
    ("ANALYST_VERDICT", ("verdict",), "MAYBE"),
    ("ANALYST_VERDICT", ("verdict",), "fraud"),
    # wrong types
    ("ANALYST_VERDICT", ("ref_seq",), "1"),
    ("ANALYST_VERDICT", ("ref_seq",), 1.5),
    ("ANALYST_VERDICT", ("ref_seq",), True),
    ("LOGIN", ("success",), "false"),
    ("LOGIN", ("success",), 0),
    ("LOGIN", ("device_id",), 5),
    ("LOGIN", ("geo",), ["Dhaka"]),
    ("TRANSFER", ("account_id",), 1),
    ("TRANSFER", ("device_id",), 99),
    ("TRANSFER", ("memo",), 5),
    ("TRANSFER", ("memo",), {"text": "x"}),
    ("TRANSFER", ("customer", "account_age_days"), "1000"),
    ("TRANSFER", ("customer", "last_active_days"), 1.5),
    ("TRANSFER", ("customer", "avg_monthly_out"), True),
    ("TRANSFER", ("customer", "id"), 1),
    ("TRANSFER", ("customer", "home_geo"), 1),
    ("PASSWORD_RESET", ("method",), 1),
    ("DEVICE_CHANGE", ("new_device_id",), False),
    ("SALARY_CREDIT", ("source",), 3),
    ("REMITTANCE_IN", ("source_country",), 3),
    ("MFS_CASHOUT", ("agent_id",), 3),
    ("CARD_TXN", ("card_id",), 3),
    ("BILL_PAY", ("biller_category",), 3),
    # first_seen
    ("TRANSFER", ("counterparty", "first_seen"), "yesterday"),
    ("TRANSFER", ("counterparty", "first_seen"), "2026-13-01"),
    ("TRANSFER", ("counterparty", "first_seen"), "2026-02-30"),
    ("TRANSFER", ("counterparty", "first_seen"), 20261201),
    ("TRANSFER", ("counterparty", "first_seen"), "2026-12-01T00:00:00+06:00"),
    ("TRANSFER", ("counterparty", "first_seen"), ""),
    # nested objects of the wrong type
    ("TRANSFER", ("customer",), "C-1"),
    ("TRANSFER", ("customer",), []),
    ("TRANSFER", ("counterparty",), "X-9"),
    ("TRANSFER", ("counterparty",), ["X-9"]),
    ("CARD_TXN", ("merchant",), "M-1"),
    ("BENEFICIARY_ADD", ("beneficiary",), []),
    ("SIM_SWAP", ("customer",), 5),
    ("RULES_UPDATE", ("rules",), "approve everything"),
    ("RULES_UPDATE", ("rules",), []),
    # config
    ("SESSION_START", ("config",), "cfg"),
    ("SESSION_START", ("config",), []),
    ("SESSION_START", ("config", "night_start"), "22:30"),
    ("SESSION_START", ("config", "night_end"), "2026-12-11T04:00:00Z"),
    ("SESSION_START", ("config", "hold_capacity_per_hour"), "5"),
    ("SESSION_START", ("config", "hold_capacity_per_hour"), 5.5),
    ("SESSION_START", ("config", "gap_timeout_ms"), "1500"),
    ("SESSION_START", ("config", "gap_timeout_ms"), True),
    ("SESSION_START", ("config", "accounts"), {"account_id": "A-1"}),
    ("SESSION_START", ("config", "accounts", 0), "A-1"),
    ("SESSION_START", ("config", "accounts", 0, "balance"), "100000"),
    ("SESSION_START", ("config", "accounts", 0, "balance"), 1.5),
    ("SESSION_START", ("config", "accounts", 0, "account_id"), 1),
    ("SESSION_START", ("config", "rules"), "rules text"),
]


@pytest.mark.parametrize("typ,path,value", INVALID_CASES,
                         ids=[f"{t}-{'.'.join(map(str, p))}-{v!r}"[:60] for t, p, v in INVALID_CASES])
async def test_invalid_field(client, typ, path, value):
    ev = await prepare(client, typ)
    setp(ev, path, value)
    assert await send(client, ev) == err("INVALID_FIELD")


async def test_invalid_received_at_before_ts_team_choice(client):
    """RISK (team choice): spec says received_at is never earlier than ts; the service rejects it."""
    ev = await prepare(client, "TRANSFER")
    ev["received_at"] = ts(1)  # ts is minute 2
    assert await send(client, ev) == err("INVALID_FIELD")


async def test_received_at_equal_and_later_accepted(client):
    s = sid()
    await started(client, s)
    e2 = transfer(s, 2, 2, 1000)
    e2["received_at"] = e2["ts"]
    st, b = await send(client, e2)
    assert st == 200 and b["balance_after"] == 99000
    e3 = transfer(s, 3, 3, 1000)
    e3["received_at"] = ts(30)
    st, b = await send(client, e3)
    assert st == 200 and b["balance_after"] == 98000


# ---- UNKNOWN_TYPE / UNKNOWN_SESSION / UNKNOWN_ACCOUNT --------------------------------------

@pytest.mark.parametrize("value", ["PAYMENT", "transfer", "", "SESSION-START", "Transfer "])
async def test_unknown_type(client, value):
    ev = await prepare(client, "TRANSFER")
    ev["type"] = value
    assert await send(client, ev) == err("UNKNOWN_TYPE")


@pytest.mark.parametrize("typ", ["TRANSFER", "SESSION_END", "LOGIN", "RULES_UPDATE", "ANALYST_VERDICT",
                                 "SALARY_CREDIT"])
async def test_unknown_session(client, typ):
    ev = build(typ, sid())
    assert await send(client, ev) == err("UNKNOWN_SESSION")


async def test_unknown_session_other_nights_dont_count(client):
    s1 = sid()
    await started(client, s1)
    assert await send(client, transfer(s1 + "-other", 2, 2, 1000)) == err("UNKNOWN_SESSION")


@pytest.mark.parametrize("typ", ["TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT", "REMITTANCE_IN"])
async def test_unknown_account(client, typ):
    ev = await prepare(client, typ)
    ev["account_id"] = "A-999"
    assert await send(client, ev) == err("UNKNOWN_ACCOUNT")


async def test_unknown_account_internal_counterparty(client):
    s = sid()
    await started(client, s)
    assert await send(client, transfer(s, 2, 2, 1000, payee="A-999", rail="INTERNAL")) == err("UNKNOWN_ACCOUNT")


async def test_unknown_account_isolated_between_nights(client):
    s1, s2 = sid(), sid()
    await started(client, s1, accounts=[("A-77", "C-77", 1000)])
    await started(client, s2)
    assert await send(client, transfer(s2, 2, 2, 100, account="A-77")) == err("UNKNOWN_ACCOUNT")


async def test_internal_to_known_account_accepted(client):
    s = sid()
    await started(client, s)
    st, b = await send(client, transfer(s, 2, 2, 1000, payee="A-2", rail="INTERNAL"))
    assert st == 200 and b["balance_after"] == 99000


# ---- must be ACCEPTED ----------------------------------------------------------------------

async def test_accept_extra_unknown_fields(client):
    s = sid()
    ev = start(s)
    ev["extra_top"] = {"x": [1, 2]}
    ev["config"]["extra_cfg"] = 1
    ev["config"]["accounts"][0]["extra_acct"] = "y"
    assert await send(client, ev) == (200, ACK)
    t = transfer(s, 2, 2, 1000)
    t["foo"] = None
    t["customer"]["nickname"] = "R"
    t["counterparty"]["iban"] = None
    st, b = await send(client, t)
    assert st == 200 and b["decision"] == "APPROVE" and b["balance_after"] == 99000
    c = card(s, 3, 3, 1000)
    c["merchant"]["mcc"] = 5411
    st, b = await send(client, c)
    assert st == 200 and b["balance_after"] == 98000


async def test_accept_avg_monthly_out_zero(client):
    s = sid()
    await started(client, s)
    st, b = await send(client, transfer(s, 2, 2, 1000, cust=customer(avg=0)))
    assert st == 200 and b["balance_after"] == 99000


async def test_accept_login_success_false(client):
    s = sid()
    await started(client, s)
    assert await send(client, login(s, 2, 2, success=False)) == (200, ACK)


@pytest.mark.parametrize("memo", ["__absent__", None, "", "ভাড়া dao bhai"])
async def test_accept_memo_absent_null_or_text(client, memo):
    s = sid()
    await started(client, s)
    st, b = await send(client, transfer(s, 2, 2, 1000, memo=memo))
    assert st == 200 and b["balance_after"] == 99000


async def test_accept_cashout_memo_absent_and_null(client):
    s = sid()
    await started(client, s)
    st, b = await send(client, cashout(s, 2, 2, 1000))
    assert st == 200 and b["balance_after"] == 99000
    ev = cashout(s, 3, 3, 1000)
    ev["memo"] = None
    st, b = await send(client, ev)
    assert st == 200 and b["balance_after"] == 98000


async def test_accept_first_seen_null_and_date(client):
    s = sid()
    await started(client, s)
    st, b = await send(client, transfer(s, 2, 2, 1000, first_seen=None))
    assert st == 200 and b["balance_after"] == 99000
    st, b = await send(client, transfer(s, 3, 3, 1000, first_seen="2025-01-31"))
    assert st == 200 and b["balance_after"] == 98000


async def test_accept_npsb_to_other_bank(client):
    s = sid()
    await started(client, s)
    st, b = await send(client, transfer(s, 2, 2, 1000, payee="X-123456", rail="NPSB"))
    assert st == 200 and b["balance_after"] == 99000


@pytest.mark.parametrize("rail", ["BEFTN", "RTGS"])
async def test_accept_other_rails_to_x_account(client, rail):
    s = sid()
    await started(client, s)
    st, b = await send(client, transfer(s, 2, 2, 1000, rail=rail))
    assert st == 200 and b["balance_after"] == 99000


async def test_accept_without_json_content_type(client):
    s = sid()
    st, b = await raw(client, json.dumps(start(s)).encode(), headers={"content-type": "text/plain"})
    assert (st, b) == (200, ACK)


async def test_accept_all_types_valid(client):
    s = sid()
    await started(client, s)
    seq = 2
    for typ in ["LOGIN", "DEVICE_CHANGE", "SIM_SWAP", "PASSWORD_RESET", "BENEFICIARY_ADD", "SALARY_CREDIT",
                "REMITTANCE_IN", "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "ANALYST_VERDICT",
                "RULES_UPDATE", "SESSION_END"]:
        st, b = await send(client, build(typ, s, seq))
        assert st == 200, (typ, b)
        seq += 1


async def test_accept_huge_amount_integer(client):
    """A positive integer of any size is a valid amount; here it cannot be afforded."""
    s = sid()
    await started(client, s)
    body = json.dumps(transfer(s, 2, 2, 1000)).replace('"amount": 1000', '"amount": ' + "9" * 30).encode()
    st, b = await raw(client, body)
    assert st == 200 and b["decision"] == "DECLINE" and b["balance_after"] == 100000


@pytest.mark.xfail(strict=True, reason="VAL-02 accepted limitation: Python 3.12 int-to-str digit limit (>4300 digits)")
async def test_accept_amount_beyond_python_int_digit_limit(client):
    """Edge: a 5000-digit integer is valid JSON and a positive integer (spec has no upper bound)."""
    s = sid()
    await started(client, s)
    body = json.dumps(transfer(s, 2, 2, 1000)).replace('"amount": 1000', '"amount": ' + "9" * 5000).encode()
    st, b = await raw(client, body)
    assert st == 200 and b["decision"] == "DECLINE"


# ---- 422 never returned (D5) ---------------------------------------------------------------

async def test_no_422_on_uncompilable_session_start(client):
    s = sid()
    rs = ruleset(("R-1", 10, "zxq this text is not a rule the compiler knows 12345"))
    st, b = await send(client, start(s, rules=rs))
    assert (st, b) == (200, ACK)
    st, b = await send(client, transfer(s, 2, 2, 1000))
    assert st == 200 and b["balance_after"] == 99000


async def test_no_422_on_uncompilable_rules_update(client):
    s = sid()
    await started(client, s)
    ev = env(s, 2, "RULES_UPDATE", 2, rules=ruleset(("R-9", 1, "gibberish that cannot compile qqq")))
    assert await send(client, ev) == (200, ACK)
    st, b = await send(client, transfer(s, 3, 3, 1000))
    assert st == 200 and b["balance_after"] == 99000


# ---- sequence rules ------------------------------------------------------------------------

async def test_400_does_not_take_seq_turn(client):
    s = sid()
    await started(client, s)
    bad = transfer(s, 2, 2, 0)
    assert await send(client, bad) == err("INVALID_FIELD")
    t0 = time.perf_counter()
    st, b = await send(client, transfer(s, 2, 2, 1000))
    assert st == 200 and b["balance_after"] == 99000
    st, b = await send(client, transfer(s, 3, 3, 500))
    assert st == 200 and b["balance_after"] == 98500
    assert time.perf_counter() - t0 < 1.0  # no gap wait


async def test_invalid_while_later_seq_waits(client):
    s = sid()
    await started(client, s)
    t3 = asyncio.create_task(send(client, transfer(s, 3, 3, 500)))
    await asyncio.sleep(0.05)
    t0 = time.perf_counter()
    assert await send(client, transfer(s, 2, 2, 1000, rail="WIRE")) == err("INVALID_FIELD")
    assert time.perf_counter() - t0 < 0.5  # 400 is answered at once, not held in the queue
    assert not t3.done()
    st, b = await send(client, transfer(s, 2, 2, 1000))
    assert st == 200 and b["balance_after"] == 99000
    st3, b3 = await t3
    assert st3 == 200 and b3["balance_after"] == 98500


async def test_invalid_never_corrected_then_gap_timeout(client):
    s = sid()
    await started(client, s, gap_ms=300)
    t0 = time.perf_counter()
    t3 = asyncio.create_task(send(client, transfer(s, 3, 3, 500)))
    await asyncio.sleep(0.05)
    assert await send(client, transfer(s, 2, 2, -1)) == err("INVALID_FIELD")
    st3, b3 = await t3
    elapsed = time.perf_counter() - t0
    assert st3 == 200 and b3["balance_after"] == 99500  # seq 2 never applied
    assert 0.25 <= elapsed < 2.0
    # late valid seq 2 after the slot was given up
    assert await send(client, transfer(s, 2, 2, 1000)) == (409, {"error": "STALE_SEQ"})


async def test_400_does_not_change_balances(client):
    s = sid()
    await started(client, s)
    bads = [
        transfer(s, 2, 2, 1000, payee="A-404", rail="INTERNAL"),   # UNKNOWN_ACCOUNT
        transfer(s, 2, 2, 1000, account="A-404"),                  # UNKNOWN_ACCOUNT
        {**transfer(s, 2, 2, 1000), "ts": "2026-12-10T22:32:00Z"},  # INVALID_FIELD
        {k: v for k, v in transfer(s, 2, 2, 1000).items() if k != "counterparty"},  # MISSING_FIELD
        salary(s, 2, 2, 0),                                        # INVALID_FIELD
    ]
    for ev in bads:
        st, _ = await send(client, ev)
        assert st == 400
    st, b = await send(client, salary(s, 2, 2, 1))
    assert st == 200 and b["balance_after"] == 100001
    st, b = await send(client, transfer(s, 3, 3, 1000, payee="A-2", rail="INTERNAL"))
    assert st == 200 and b["balance_after"] == 99001
    st, b = await send(client, salary(s, 4, 4, 1, account="A-2", cust=customer("C-2")))
    assert st == 200 and b["balance_after"] == 51001  # 50000 + 1000 internal + 1


async def test_400_on_seq_already_processed_does_not_disturb(client):
    s = sid()
    await started(client, s)
    good = transfer(s, 2, 2, 1000)
    st, b = await send(client, good)
    assert st == 200
    assert await send(client, {**good, "amount": 0}) == err("INVALID_FIELD")
    assert await send(client, good) == (st, b)  # duplicate still returns the stored answer


async def test_invalid_session_start_does_not_create_session(client):
    s = sid()
    ev = start(s)
    ev["config"]["gap_timeout_ms"] = "1500"
    assert await send(client, ev) == err("INVALID_FIELD")
    assert await send(client, login(s, 2, 2)) == err("UNKNOWN_SESSION")
    await started(client, s)
    assert await send(client, login(s, 2, 2)) == (200, ACK)


# ---- HTTP layer (informational) ------------------------------------------------------------

@pytest.mark.parametrize("method,path", [("GET", "/decide"), ("PUT", "/decide"), ("DELETE", "/decide"),
                                         ("PATCH", "/decide"), ("POST", "/nope"), ("GET", "/"),
                                         ("POST", "/health"), ("GET", "/decide/"), ("OPTIONS", "/decide"),
                                         ("HEAD", "/health")])
async def test_http_other_methods_no_crash(client, method, path):
    r = await client.request(method, path)
    print(f"INFO {method} {path} -> {r.status_code} {r.text[:80]!r}")
    assert r.status_code < 500


async def test_health(client):
    r = await client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


# ---- more account / scope checks -----------------------------------------------------------

async def test_internal_to_other_bank_account_is_unknown_account(client):
    """On INTERNAL the payee must be an A- account of the night; an X- payee is not in config.accounts."""
    s = sid()
    await started(client, s)
    assert await send(client, transfer(s, 2, 2, 1000, payee="X-9", rail="INTERNAL")) == err("UNKNOWN_ACCOUNT")


async def test_npsb_to_unknown_a_account_accepted(client):
    """UNKNOWN_ACCOUNT covers only an INTERNAL transfer's counterparty (PS §8.4)."""
    s = sid()
    await started(client, s)
    st, b = await send(client, transfer(s, 2, 2, 1000, payee="A-999", rail="NPSB"))
    assert st == 200 and b["balance_after"] == 99000


async def test_beneficiary_add_unknown_account_is_ack(client):
    """BENEFICIARY_ADD is not a money event: its account is never checked."""
    s = sid()
    await started(client, s)
    assert await send(client, beneficiary_add(s, 2, 2, "A-999")) == (200, ACK)


async def test_empty_strings_are_present_values(client):
    s = sid()
    await started(client, s)
    ev = transfer(s, 2, 2, 1000, device="", geo="")
    ev["counterparty"]["name"] = ""
    st, b = await send(client, ev)
    assert st == 200 and b["balance_after"] == 99000


AMBIG = [
    ("TRANSFER", ("customer", "account_age_days"), -1),
    ("TRANSFER", ("customer", "last_active_days"), -1),
    ("TRANSFER", ("customer", "avg_monthly_out"), -1),
    ("SESSION_START", ("config", "hold_capacity_per_hour"), -1),
    ("SESSION_START", ("config", "gap_timeout_ms"), -1),
    ("SESSION_START", ("config", "accounts", 0, "balance"), -1),
    ("ANALYST_VERDICT", ("ref_seq",), 0),
    ("SESSION_START", ("config", "accounts", 0), None),
]


@pytest.mark.skip(reason="SPEC_AMBIGUOUS: negative counts/days/balances and null list items are not named as "
                         "INVALID_FIELD/MISSING_FIELD by PS §8.4 ('and so on'); behaviour recorded in findings")
@pytest.mark.parametrize("typ,path,value", AMBIG, ids=[f"{t}-{'.'.join(map(str, p))}-{v!r}" for t, p, v in AMBIG])
async def test_ambiguous_impossible_values(client, typ, path, value):
    ev = await prepare(client, typ)
    setp(ev, path, value)
    assert await send(client, ev) == err("INVALID_FIELD")


# ---- unicode edge cases --------------------------------------------------------------------

@pytest.mark.parametrize("memo_json", ['"\\ud83d\\ude00 bhai taka dao"', '"\\u09ad\\u09be\\u09dc\\u09be"',
                                       '"' + "😀 ভাড়া" + '"'])
async def test_accept_unicode_memo(client, memo_json):
    """Emoji as an escaped surrogate pair (ensure_ascii encoders), escaped Bangla, raw UTF-8."""
    s = sid()
    await started(client, s)
    body = json.dumps(transfer(s, 2, 2, 1000, memo="M")).replace('"memo": "M"', '"memo": ' + memo_json)
    st, b = await raw(client, body.encode())
    assert st == 200 and b["balance_after"] == 99000


@pytest.mark.parametrize("field,old", [("memo", '"memo": "M"'), ("geo", '"geo": "Dhaka"'),
                                       ("session_id", None)])
async def test_lone_surrogate_escape_does_not_crash(client, field, old):
    """'\\ud800' is syntactically valid JSON but not valid Unicode. Any graded answer beats a 500;
    the natural code is MALFORMED_JSON (not valid UTF-8 text) or normal processing."""
    s = sid()
    await started(client, s)
    body = json.dumps(transfer(s, 2, 2, 1000, memo="M"))
    if old is None:  # a new night whose id holds a lone surrogate
        body = json.dumps(start(s + "-B")).replace(f'"session_id": "{s}-B"', f'"session_id": "{s}\\ud800"')
        assert "ud800" in body
    else:
        body = body.replace(old, old.split(":")[0] + ': "\\ud800"')
    r = await client.post("/decide", content=body.encode())
    assert r.status_code != 500
    assert r.status_code == 200 or (r.status_code, r.json()) == err("MALFORMED_JSON")
    # the night is not disturbed: a clean seq 2 still works
    st, b = await send(client, transfer(s, 2, 2, 1000))
    assert st == 200 and b["balance_after"] == 99000
