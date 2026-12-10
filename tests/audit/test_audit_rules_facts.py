"""Adversarial audit: rule engine, facts and features (RL §1.2-1.6, §2; PS §8.2, §10).

Every expected value below is derived by hand from the official keyword table, never from app code.
Times: seconds after 22:30:00 Dhaka, 10 Dec 2026 (second resolution).
"""

from __future__ import annotations

import itertools
import uuid
from datetime import datetime, timedelta

import pytest

from app.rules.engine import MISSING, eval_condition, eval_leaf
from app.timeutil import DHAKA
from tests.unit.helpers import LEAF, compiled, post

BASE = datetime(2026, 12, 10, 22, 30, tzinfo=DHAKA)
NEVER = "__never_matches__"


def T(sec: int) -> str:
    return (BASE + timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M:%S+06:00")


def cust(cid="C-1", home="Dhaka", avg=30000):
    return {"id": cid, "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000,
            "last_active_days": 1, "avg_monthly_out": avg, "home_geo": home}


def E(typ, sec, **f):
    ev = {"type": typ, "ts": T(sec), "received_at": T(sec)}
    ev.update(f)
    return ev


def TR(sec, amount=1000, acct="A-1", c="C-1", payee="X-9", first_seen="2026-01-01", device="D-1", geo="Dhaka",
       memo="__absent__", home="Dhaka", avg=30000):
    ev = E("TRANSFER", sec, customer=cust(c, home, avg), account_id=acct, amount=amount, rail="NPSB", device_id=device,
           geo=geo, counterparty={"account_id": payee, "bank": "B", "name": "P", "first_seen": first_seen})
    if memo != "__absent__":
        ev["memo"] = memo
    return ev


def CO(sec, amount=1000, acct="A-1", c="C-1", agent="AG-1", memo="__absent__"):
    ev = E("MFS_CASHOUT", sec, customer=cust(c), account_id=acct, amount=amount, agent_id=agent, geo="Dhaka")
    if memo != "__absent__":
        ev["memo"] = memo
    return ev


def CARD(sec, amount=1000, acct="A-1", c="C-1", card="K-1"):
    return E("CARD_TXN", sec, customer=cust(c), account_id=acct, amount=amount, card_id=card,
             merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="ONLINE")


def BILL(sec, amount=1000, acct="A-1", c="C-1"):
    return E("BILL_PAY", sec, customer=cust(c), account_id=acct, amount=amount, biller_category="ELECTRICITY")


def LOGIN(sec, success=False, c="C-1", device="D-1"):
    return E("LOGIN", sec, customer=cust(c), device_id=device, geo="Dhaka", success=success)


def SIM(sec, c="C-1"):
    return E("SIM_SWAP", sec, customer=cust(c))


def DEVCH(sec, c="C-1", new="D-NEW"):
    return E("DEVICE_CHANGE", sec, customer=cust(c), old_device_id="D-OLD", new_device_id=new)


def RESET(sec, c="C-1", method="SMS_OTP"):
    return E("PASSWORD_RESET", sec, customer=cust(c), device_id="D-1", method=method)


def BADD(sec, payee="X-9", c="C-1"):
    return E("BENEFICIARY_ADD", sec, customer=cust(c), beneficiary={"account_id": payee, "bank": "B", "name": "P"})


def SAL(sec, amount, acct="A-1", c="C-1"):
    return E("SALARY_CREDIT", sec, customer=cust(c), account_id=acct, amount=amount, source="Employer")


ACCOUNTS = [("A-1", "C-1", 10_000_000), ("A-2", "C-2", 10_000_000), ("A-3", "C-3", 10_000_000)]


def reader(compiler, names, tag="R"):
    """A rule that reads every name in `names` and can never match."""
    text = f"AUDIT READER {tag} {uuid.uuid4().hex}"
    compiler.register(text, compiled({"all": [LEAF(n, "eq", NEVER) for n in names]
                                      + [LEAF("event.type", "eq", NEVER)]}, "HOLD", "MULE_ACTIVITY"))
    return text


def rs(*rules, default=("APPROVE", "NONE")):
    """rules: (id, priority, text[, enabled])."""
    out = []
    for r in rules:
        out.append({"id": r[0], "priority": r[1], "enabled": r[3] if len(r) > 3 else True, "text": r[2]})
    return {"version": "AUDIT", "default": {"decision": default[0], "reason": default[1]}, "rules": out}


async def night(client, rules, events, accounts=ACCOUNTS):
    """Run SESSION_START + events; return list of (status, body) for the events."""
    sid = "AUD-RF-" + uuid.uuid4().hex[:12]
    start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": T(0), "received_at": T(0),
             "config": {"night_start": T(0), "night_end": T(330 * 60), "hold_capacity_per_hour": 5,
                        "gap_timeout_ms": 1500,
                        "accounts": [{"account_id": a, "customer_id": c, "balance": b} for a, c, b in accounts],
                        "rules": rules}}
    st, _ = await post(client, start)
    assert st == 200
    out = []
    for i, ev in enumerate(events, start=2):
        ev = dict(ev)
        ev["session_id"], ev["seq"] = sid, i
        out.append(await post(client, ev))
    return out


async def facts_of(client, compiler, names, events):
    out = await night(client, rs(("R-READ", 1, reader(compiler, names))), events)
    st, body = out[-1]
    assert st == 200, body
    return body.get("facts", {})


# ---------------------------------------------------------------- features: window edges, +cur

# (feature, history builder at sec 0, current builder at sec s, W, value-at-edge, value-just-outside)
W_CASES = [
    ("f.bills_20m", lambda s: BILL(s), lambda s: TR(s), 20, 1, 0),
    ("f.card_30m", lambda s: CARD(s), lambda s: CARD(s), 30, 1, 0),
    ("f.card_cnt_5m", lambda s: CARD(s), lambda s: CARD(s), 5, 1, 0),
    ("f.card_count_10m", lambda s: CARD(s), lambda s: CARD(s), 10, 1, 0),
    ("f.card_max_120m", lambda s: CARD(s, 700), lambda s: CARD(s, 50), 120, 700, 50),
    ("f.card_max_30m", lambda s: CARD(s, 700), lambda s: CARD(s, 50), 30, 700, None),
    ("f.card_txn_15m", lambda s: CARD(s), lambda s: CARD(s), 15, 1, 0),
    ("f.cash_count_60m", lambda s: CO(s), lambda s: CO(s), 60, 1, 0),
    ("f.cash_max_45m", lambda s: CO(s, 700), lambda s: CO(s, 50), 45, 700, None),
    ("f.cashouts_10m", lambda s: CO(s), lambda s: CO(s), 10, 1, 0),
    ("f.cp_senders_30m", lambda s: TR(s, acct="A-2", c="C-2"), lambda s: TR(s), 30, 2, 1),
    ("f.cust_amt_60m", lambda s: TR(s, 1000), lambda s: TR(s, 500), 60, 1000, 0),
    ("f.dev_big_60m", lambda s: TR(s, 10000), lambda s: TR(s, 10000), 60, 1, 0),
    ("f.dev_fail_30m", lambda s: LOGIN(s, False), lambda s: TR(s), 30, 1, 0),
    ("f.dev_people_60m", lambda s: LOGIN(s, True, c="C-2"), lambda s: TR(s), 60, 1, 0),
    ("f.devices_60m", lambda s: LOGIN(s, True, device="D-7"), lambda s: TR(s), 60, 1, 0),
    ("f.failed_25m", lambda s: LOGIN(s, False), lambda s: TR(s), 25, 1, 0),
    ("f.failed_logins_20m", lambda s: LOGIN(s, False), lambda s: TR(s), 20, 1, 0),
    ("f.failed_logins_30m", lambda s: LOGIN(s, False), lambda s: TR(s), 30, 1, 0),
    ("f.failed_logins_45m", lambda s: LOGIN(s, False), lambda s: TR(s), 45, 1, 0),
    ("f.failed_logins_60m", lambda s: LOGIN(s, False), lambda s: TR(s), 60, 1, 0),
    ("f.out_cnt_60m", lambda s: BILL(s), lambda s: TR(s), 60, 1, 0),
    ("f.out_count_10m", lambda s: CARD(s), lambda s: TR(s), 10, 1, 0),
    ("f.out_count_15m", lambda s: CO(s), lambda s: TR(s), 15, 1, 0),
    ("f.out_count_20m", lambda s: TR(s), lambda s: TR(s), 20, 1, 0),
    ("f.out_count_25m", lambda s: BILL(s), lambda s: CARD(s), 25, 1, 0),
    ("f.out_count_30m", lambda s: TR(s), lambda s: CO(s), 30, 1, 0),
    ("f.out_new_sum_90m", lambda s: TR(s, 1000, first_seen=None), lambda s: TR(s, 500, first_seen=None), 90, 1000, 0),
    ("f.out_sum_30m_inc", lambda s: TR(s, 1000), lambda s: TR(s, 500), 30, 1500, 500),
    ("f.out_sum_15m", lambda s: CARD(s, 1000), lambda s: TR(s, 500), 15, 1000, 0),
    ("f.out_sum_30m", lambda s: BILL(s, 1000), lambda s: TR(s, 500), 30, 1000, 0),
    ("f.out_sum_60m", lambda s: CO(s, 1000), lambda s: TR(s, 500), 60, 1000, 0),
    ("f.out_sum_90m", lambda s: TR(s, 1000), lambda s: TR(s, 500), 90, 1000, 0),
    ("f.payers_60m", lambda s: TR(s, acct="A-2", c="C-2"), lambda s: TR(s), 60, 1, 0),
    ("f.senders_15m", lambda s: TR(s, acct="A-2", c="C-2"), lambda s: TR(s), 15, 2, 1),
    ("f.senders_to_cp_60m", lambda s: TR(s, acct="A-2", c="C-2"), lambda s: TR(s), 60, 2, 1),
    ("f.small_card_10m", lambda s: CARD(s, 100), lambda s: CARD(s, 100), 10, 1, 0),
    ("f.tr_max_60m", lambda s: TR(s, 700), lambda s: TR(s, 50), 60, 700, None),
    ("f.agents_90m", lambda s: CO(s, agent="AG-1"), lambda s: CO(s, agent="AG-2"), 90, 2, 1),
]


@pytest.mark.parametrize("name,hist,cur,w,at_edge,outside", W_CASES, ids=[c[0] for c in W_CASES])
async def test_feature_window_edges(client, compiler, name, hist, cur, w, at_edge, outside):
    f_edge = await facts_of(client, compiler, [name], [hist(60), cur(60 + w * 60)])
    assert f_edge.get(name, "ABSENT") == at_edge, f"{name} exactly {w} min before"
    f_out = await facts_of(client, compiler, [name], [hist(60), cur(60 + w * 60 + 1)])
    assert f_out.get(name, "ABSENT") == outside, f"{name} {w} min + 1 s before"


NO_HISTORY = {
    "f.agents_90m": ("CO", 1), "f.card_max_120m": ("CARD", 1000), "f.cp_senders_30m": ("TR", 1),
    "f.out_sum_30m_inc": ("TR", 1000), "f.senders_15m": ("TR", 1), "f.senders_to_cp_60m": ("TR", 1),
    "f.card_max_30m": ("CARD", None), "f.cash_max_45m": ("CO", None), "f.tr_max_60m": ("TR", None),
    "f.last_memo": ("TR", None), "f.last_out_memo": ("TR", None), "f.last_reset_method": ("TR", None),
    "f.new_device": ("TR", None), "f.mins_since_device_change": ("TR", None), "f.mins_since_fail": ("TR", None),
    "f.mins_since_login": ("TR", None), "f.mins_since_out": ("TR", None), "f.mins_since_reset": ("TR", None),
    "f.mins_since_sim_swap": ("TR", None), "f.bills_20m": ("TR", 0), "f.out_count_10m": ("TR", 0),
    "f.cust_amt_60m": ("TR", 0), "f.out_new_sum_90m": ("TR", 0), "f.dev_people_60m": ("TR", 0),
    "f.payers_60m": ("TR", 0), "f.failed_25m": ("TR", 0), "f.cash_count_60m": ("CO", 0),
}


@pytest.mark.parametrize("name", sorted(NO_HISTORY))
async def test_feature_no_history(client, compiler, name):
    kind, expected = NO_HISTORY[name]
    cur = {"TR": TR, "CO": CO, "CARD": CARD}[kind](60, 1000)
    f = await facts_of(client, compiler, [name], [cur])
    assert name in f and f[name] == expected


async def test_feature_other_keys_do_not_count(client, compiler):
    names = ["f.out_count_30m", "f.out_sum_60m", "f.card_30m", "f.cash_count_60m", "f.failed_logins_60m",
             "f.dev_fail_30m", "f.devices_60m", "f.payers_60m", "f.mins_since_sim_swap", "f.mins_since_out",
             "f.tr_max_60m", "f.dev_big_60m", "f.last_memo", "f.new_device"]
    noise = [TR(60, 5000, acct="A-2", c="C-2", payee="X-8", device="D-2", memo="noise"),
             CARD(70, card="K-2", acct="A-2", c="C-2"), CO(80, acct="A-2", c="C-2"),
             LOGIN(90, False, c="C-2", device="D-2"), SIM(100, c="C-2"), DEVCH(110, c="C-2"),
             TR(120, 20000, acct="A-2", c="C-2", payee="X-7", device="D-2")]
    f = await facts_of(client, compiler, names, noise + [TR(600, 100, payee="X-9", device="D-1")])
    assert f == {"f.out_count_30m": 0, "f.out_sum_60m": 0, "f.card_30m": None, "f.cash_count_60m": 0,
                 "f.failed_logins_60m": 0, "f.dev_fail_30m": 0, "f.devices_60m": 0, "f.payers_60m": 0,
                 "f.mins_since_sim_swap": None, "f.mins_since_out": None, "f.tr_max_60m": None,
                 "f.dev_big_60m": 0, "f.last_memo": None, "f.new_device": None}


async def test_feature_counts_several_and_distinct(client, compiler):
    names = ["f.out_count_30m", "f.out_sum_30m", "f.out_sum_30m_inc", "f.agents_90m", "f.cash_max_45m",
             "f.failed_logins_30m", "f.devices_60m", "f.dev_people_60m", "f.cust_amt_60m", "f.small_card_10m"]
    evs = [LOGIN(10, False, device="D-1"), LOGIN(20, False, device="D-2"), LOGIN(30, True, device="D-2"),
           LOGIN(40, False, c="C-2", device="D-1"),
           CO(50, 300, agent="AG-1"), CO(60, 900, agent="AG-1"), CO(70, 200, agent="AG-3"),
           CARD(80, 100), CARD(90, 101), TR(100, 2000)]
    f = await facts_of(client, compiler, names, evs + [CO(200, 50, agent="AG-9")])
    # out: 3 cashouts + 2 cards + 1 transfer = 6, sum 300+900+200+100+101+2000 = 3601
    assert f == {"f.out_count_30m": 6, "f.out_sum_30m": 3601, "f.out_sum_30m_inc": 3651, "f.agents_90m": 3,
                 "f.cash_max_45m": 900, "f.failed_logins_30m": 2, "f.devices_60m": 2, "f.dev_people_60m": None,
                 "f.cust_amt_60m": 2000, "f.small_card_10m": None}


async def test_feature_mins_since_rounded_down(client, compiler):
    names = ["f.mins_since_device_change", "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out",
             "f.mins_since_reset", "f.mins_since_sim_swap", "counterparty.mins_since_beneficiary_add"]
    evs = [DEVCH(0), LOGIN(0, False), LOGIN(0, True), BILL(0), RESET(0), SIM(0), BADD(0)]
    f = await facts_of(client, compiler, names, evs + [TR(5 * 60 + 59)])
    assert f == {n: 5 for n in names}


async def test_feature_mins_since_uses_latest(client, compiler):
    names = ["f.mins_since_sim_swap", "f.mins_since_out", "f.mins_since_fail", "f.mins_since_login"]
    evs = [SIM(0), SIM(600), CO(0), CARD(300), LOGIN(0, False), LOGIN(120, True), LOGIN(240, False)]
    f = await facts_of(client, compiler, names, evs + [TR(1200)])
    assert f == {"f.mins_since_sim_swap": 10, "f.mins_since_out": 15, "f.mins_since_fail": 16,
                 "f.mins_since_login": 18}


async def test_feature_latest_value_features(client, compiler):
    names = ["f.last_memo", "f.last_out_memo", "f.last_reset_method", "f.new_device"]
    evs = [TR(0, memo="first"), TR(10), CO(20, memo="cash out"), RESET(30, method="CALL_CENTER"), RESET(40),
           DEVCH(50, new="D-A"), DEVCH(60, new="D-B")]
    f = await facts_of(client, compiler, names, evs + [TR(100)])
    # last TRANSFER (sec 10) has no memo -> missing; last TRANSFER/MFS_CASHOUT is the cash-out -> "cash out"
    assert f == {"f.last_memo": None, "f.last_out_memo": "cash out", "f.last_reset_method": "SMS_OTP",
                 "f.new_device": "D-B"}


async def test_feature_current_key_missing_is_null(client, compiler):
    names = ["f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m", "f.payers_60m", "f.cp_senders_30m",
             "f.senders_15m", "f.senders_to_cp_60m", "f.card_30m", "f.agents_90m", "f.devices_60m",
             "txn.geo_is_home", "counterparty.is_new", "counterparty.first_seen_days",
             "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add"]
    f = await facts_of(client, compiler, names, [TR(0, 20000), CARD(60, 10)])
    assert f == {"f.dev_big_60m": None, "f.dev_fail_30m": None, "f.dev_people_60m": None, "f.payers_60m": None,
                 "f.cp_senders_30m": None, "f.senders_15m": None, "f.senders_to_cp_60m": None, "f.card_30m": 0,
                 "f.agents_90m": 0, "f.devices_60m": 0, "txn.geo_is_home": None, "counterparty.is_new": None,
                 "counterparty.first_seen_days": None, "counterparty.confirmed_fraud": None,
                 "counterparty.mins_since_beneficiary_add": None}


async def test_history_includes_declined_and_nonmoney_excludes_invalid_and_duplicate(client, compiler):
    text = reader(compiler, ["f.out_count_30m", "f.out_sum_30m", "f.failed_logins_60m"])
    sid = "AUD-RF-" + uuid.uuid4().hex[:12]
    start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": T(0), "received_at": T(0),
             "config": {"night_start": T(0), "night_end": T(330 * 60), "hold_capacity_per_hour": 5,
                        "gap_timeout_ms": 1500, "accounts": [{"account_id": "A-1", "customer_id": "C-1",
                                                              "balance": 1000}],
                        "rules": rs(("R-READ", 1, text))}}
    assert (await post(client, start))[0] == 200
    seq = 2

    async def send(ev):
        nonlocal seq
        ev = dict(ev, session_id=sid, seq=seq)
        seq += 1
        return await post(client, ev)

    st, b = await send(TR(10, 5000))                # declined: insufficient funds, still history
    assert st == 200 and b["decision"] == "DECLINE" and b["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert b.get("facts", {}) == {}
    login = LOGIN(20, False)
    st, _ = await send(login)
    dup = dict(login, session_id=sid, seq=seq - 1)
    st2, _ = await post(client, dup)                # duplicate: same seq + payload
    assert st2 == 200
    bad = dict(TR(30, 100), session_id=sid, seq=seq)
    del bad["counterparty"]
    st3, _ = await post(client, bad)                # invalid: consumes seq, not in history
    assert st3 == 400                               # PS §8.4: field errors are 400
    seq += 1
    st, b = await send(TR(40, 100))
    assert st == 200
    assert b["facts"] == {"f.out_count_30m": 1, "f.out_sum_30m": 5000, "f.failed_logins_60m": 1}


# ---------------------------------------------------------------- built-ins

async def test_txn_hour_across_midnight(client, compiler):
    # 22:30 + 5399 s = 23:59:59 ; + 5400 s = 00:00:00 next day
    f1 = await facts_of(client, compiler, ["txn.hour"], [TR(5399)])
    f2 = await facts_of(client, compiler, ["txn.hour"], [TR(5400)])
    assert (f1["txn.hour"], f2["txn.hour"]) == (23, 0)


async def test_first_seen_days_dhaka_calendar(client, compiler):
    # 00:30 Dhaka on 11 Dec is 18:30 UTC on 10 Dec: Dhaka date is 11 Dec -> 1 day after "2026-12-10"
    f = await facts_of(client, compiler, ["counterparty.first_seen_days"], [TR(7200, first_seen="2026-12-10")])
    assert f["counterparty.first_seen_days"] == 1
    f = await facts_of(client, compiler, ["counterparty.first_seen_days", "counterparty.is_new"],
                       [TR(60, first_seen="2026-12-10")])
    assert f == {"counterparty.first_seen_days": 0, "counterparty.is_new": False}
    f = await facts_of(client, compiler, ["counterparty.first_seen_days", "counterparty.is_new"],
                       [TR(60, first_seen=None)])
    assert f == {"counterparty.first_seen_days": None, "counterparty.is_new": True}


async def test_geo_is_home_and_pct(client, compiler):
    names = ["txn.geo_is_home", "txn.amount_pct_of_monthly_avg"]
    f = await facts_of(client, compiler, names, [TR(60, 1000, geo="Dhaka", home="Dhaka", avg=30000)])
    assert f == {"txn.geo_is_home": True, "txn.amount_pct_of_monthly_avg": 3}
    f = await facts_of(client, compiler, names, [TR(60, 500, geo="dhaka", home="Dhaka", avg=0)])
    assert f == {"txn.geo_is_home": False, "txn.amount_pct_of_monthly_avg": 50000}
    f = await facts_of(client, compiler, names, [CO(60, 999)])
    assert f == {"txn.geo_is_home": True, "txn.amount_pct_of_monthly_avg": 3}
    f = await facts_of(client, compiler, names, [CARD(60, 999)])
    assert f == {"txn.geo_is_home": None, "txn.amount_pct_of_monthly_avg": 3}


async def test_account_balance_is_available_before_event(client, compiler):
    hold = "AUDIT HOLD 30000 " + uuid.uuid4().hex
    compiler.register(hold, compiled(LEAF("event.amount", "eq", 30000), "HOLD", "SOCIAL_ENGINEERING_SCAM"))
    rd = reader(compiler, ["account.balance"])
    out = await night(client, rs(("R-H", 1, hold), ("R-READ", 2, rd)),
                      [TR(10, 30000), TR(20, 1000), SAL(30, 500), TR(40, 1)],
                      accounts=[("A-1", "C-1", 100000)])
    assert out[0][1]["decision"] == "HOLD" and out[0][1]["facts"]["account.balance"] == 100000
    assert out[1][1]["facts"]["account.balance"] == 70000      # after hold reserve
    assert out[3][1]["facts"]["account.balance"] == 69500      # 70000 - 1000 + 500


async def test_confirmed_fraud(client, compiler):
    rd = reader(compiler, ["counterparty.confirmed_fraud"])
    out = await night(client, rs(("R-READ", 1, rd)),
                      [TR(10, 100, payee="X-9"), TR(20, 100, payee="X-9"),
                       E("ANALYST_VERDICT", 30, ref_seq=2, verdict="FRAUD"),
                       TR(40, 100, payee="X-9", acct="A-2", c="C-2"), TR(50, 100, payee="X-8")])
    assert out[0][1]["facts"]["counterparty.confirmed_fraud"] is False
    assert out[1][1]["facts"]["counterparty.confirmed_fraud"] is False
    assert out[3][1]["facts"]["counterparty.confirmed_fraud"] is True
    assert out[4][1]["facts"]["counterparty.confirmed_fraud"] is False


async def test_mins_since_beneficiary_add_latest_same_customer(client, compiler):
    n = "counterparty.mins_since_beneficiary_add"
    f = await facts_of(client, compiler, [n], [BADD(0, "X-9"), BADD(600, "X-9"), BADD(900, "X-9", c="C-2"),
                                              BADD(1000, "X-8"), TR(1500, payee="X-9")])
    assert f[n] == 15
    f = await facts_of(client, compiler, [n], [BADD(0, "X-8"), BADD(10, "X-9", c="C-2"), TR(1500, payee="X-9")])
    assert f[n] is None


# ---------------------------------------------------------------- operators (hand-derived)

def test_operators_strict_types_and_missing():
    assert not eval_leaf(True, "eq", 1) and not eval_leaf("7000", "eq", 7000) and not eval_leaf(7000, "eq", "7000")
    for op, v in [("neq", "x"), ("not_in", ["x"]), ("not_in", []), ("eq", None), ("lt", 5)]:
        assert not eval_leaf(MISSING, op, v) and not eval_leaf(None, op, v)
        assert eval_condition({"not": {"fact": "f.risk_score", "op": op, "value": v}}, {})
    assert eval_leaf(MISSING, "is_missing", None) and not eval_leaf("", "is_missing", None)
    assert not eval_leaf(5, "in", []) and eval_leaf(5, "not_in", [])
    assert eval_condition({"all": []}, {}) is True and eval_condition({"any": []}, {}) is False
    big = 2 ** 63 + 7
    assert eval_leaf(big, "gt", 2 ** 63) and eval_leaf(big, "eq", big) and not eval_leaf(big, "lt", 2 ** 62)
    assert not eval_leaf(5, "in", ["5", True]) and eval_leaf(1, "in", [True, 1])


def test_contains_any_nfc_lower_bangla_empty():
    decomposed, composed = "Café", "café"
    assert eval_leaf(decomposed, "contains_any", [composed])
    assert eval_leaf(composed.upper(), "contains_any", ["CAFÉ"])
    assert eval_leaf("Urgent CASH please", "contains_any", ["cash"])
    assert eval_leaf("টাকা পাঠাও জরুরি", "contains_any", ["জরুরি"])
    assert eval_leaf("anything", "contains_any", [""])
    assert not eval_leaf("", "contains_any", []) and not eval_leaf(5, "contains_any", ["5"])
    assert not eval_leaf(MISSING, "contains_any", [""])


ATO02 = {"all": [LEAF("f.mins_since_sim_swap", "lte", 60), LEAF("counterparty.is_new", "eq", True),
                 {"any": [LEAF("event.amount", "gte", 50000), LEAF("f.out_count_10m", "gte", 1)]}]}


@pytest.mark.parametrize("a,b,c,d", list(itertools.product([True, False], repeat=4)))
def test_ato02_grouping_16(a, b, c, d):
    facts = {"f.mins_since_sim_swap": 60 if a else 61, "counterparty.is_new": b,
             "event.amount": 50000 if c else 49999, "f.out_count_10m": 1 if d else 0}
    assert eval_condition(ATO02, facts) is (a and b and (c or d))


# ---------------------------------------------------------------- ruleset semantics (end-to-end)

def _reg(compiler, when, decision, reason="NONE", freeze=False, stop=False):
    text = f"AUDIT RULE {uuid.uuid4().hex}"
    compiler.register(text, compiled(when, decision, reason, freeze, stop))
    return text


ALWAYS = {"all": []}


async def test_priority_tie_broken_by_codepoint_id(client, compiler):
    r9 = _reg(compiler, ALWAYS, "HOLD", "MULE_ACTIVITY", stop=True)
    r10 = _reg(compiler, ALWAYS, "DECLINE", "CARD_TESTING")
    out = await night(client, rs(("R-9", 1, r9), ("R-10", 1, r10)), [TR(10, 100)])
    b = out[0][1]
    assert b["matched_rules"] == ["R-10", "R-9"] and b["decision"] == "DECLINE"
    assert b["reason_codes"] == ["CARD_TESTING", "MULE_ACTIVITY"]


async def test_priority_ascending_and_stop_only_when_matching(client, compiler):
    stop_nomatch = _reg(compiler, LEAF("event.amount", "gt", 10 ** 9), "DECLINE", "ACCOUNT_TAKEOVER", stop=True)
    hold = _reg(compiler, ALWAYS, "HOLD", "SOCIAL_ENGINEERING_SCAM", stop=True)
    later = _reg(compiler, LEAF("f.out_sum_90m", "gte", 0), "DECLINE", "MULE_ACTIVITY",
                 freeze=True)
    out = await night(client, rs(("R-Z", 30, later), ("R-A", 10, stop_nomatch), ("R-M", 20, hold)), [TR(10, 100)])
    b = out[0][1]
    assert b["matched_rules"] == ["R-M"] and b["decision"] == "HOLD"
    assert b["reason_codes"] == ["SOCIAL_ENGINEERING_SCAM"] and b["actions"] == []
    assert b["facts"] == {"f.out_sum_90m": 0}          # read by a rule after the stop: still reported


async def test_most_severe_wins_reasons_ordered_dedup(client, compiler):
    a = _reg(compiler, ALWAYS, "APPROVE", "NONE")
    h = _reg(compiler, ALWAYS, "HOLD", "MULE_ACTIVITY")
    h2 = _reg(compiler, ALWAYS, "HOLD", "MULE_ACTIVITY")
    d = _reg(compiler, ALWAYS, "DECLINE", "CARD_TESTING")
    out = await night(client, rs(("R-1", 1, a), ("R-2", 2, h), ("R-3", 3, h2), ("R-4", 4, d)), [TR(10, 100)])
    b = out[0][1]
    assert b["decision"] == "DECLINE" and b["matched_rules"] == ["R-1", "R-2", "R-3", "R-4"]
    assert b["reason_codes"] == ["MULE_ACTIVITY", "CARD_TESTING"]
    assert b["actions"] == []


async def test_default_when_nothing_matches(client, compiler):
    nm = _reg(compiler, LEAF("event.amount", "gt", 10 ** 9), "DECLINE", "ACCOUNT_TAKEOVER")
    out = await night(client, rs(("R-1", 1, nm), default=("HOLD", "DORMANT_REACTIVATION")), [TR(10, 100)])
    b = out[0][1]
    assert (b["decision"], b["reason_codes"], b["matched_rules"]) == ("HOLD", ["DORMANT_REACTIVATION"], [])


async def test_disabled_rule_skipped_and_facts_not_reported(client, compiler):
    dis = _reg(compiler, LEAF("f.out_count_10m", "gte", 0), "DECLINE", "ACCOUNT_TAKEOVER", freeze=True)
    rd = reader(compiler, ["txn.hour"])
    out = await night(client, rs(("R-D", 1, dis, False), ("R-READ", 2, rd)), [TR(10, 100)])
    b = out[0][1]
    assert b["decision"] == "APPROVE" and b["matched_rules"] == []
    assert b["facts"] == {"txn.hour": 22}


async def test_facts_short_circuit_undefined_and_event_fields(client, compiler):
    # all() short-circuits on the first false leaf; later facts must still be reported
    when = {"all": [LEAF("event.amount", "gt", 10 ** 9),
                    {"any": [LEAF("f.out_count_15m", "gte", 0), LEAF("txn.hour", "gte", 0)]},
                    LEAF("f.risk_score", "gt", 1), LEAF("UNDEFINED:risk", "gt", 1),
                    {"not": LEAF("account.balance", "lt", 0)}]}
    r = _reg(compiler, when, "DECLINE", "ACCOUNT_TAKEOVER")
    out = await night(client, rs(("R-1", 1, r)), [TR(10, 100)])
    f = out[0][1]["facts"]
    assert "event.amount" not in f
    assert f.get("f.risk_score", None) is None and f.get("UNDEFINED:risk", None) is None
    assert {k: v for k, v in f.items() if k in ("f.out_count_15m", "txn.hour", "account.balance")} == \
        {"f.out_count_15m": 0, "txn.hour": 22, "account.balance": 10_000_000}


async def test_frozen_step_has_no_facts(client, compiler):
    fr = _reg(compiler, LEAF("event.amount", "eq", 777), "DECLINE", "ACCOUNT_TAKEOVER", freeze=True)
    rd = reader(compiler, ["f.out_count_10m", "txn.hour"])
    out = await night(client, rs(("R-F", 1, fr), ("R-READ", 2, rd)), [TR(10, 777), TR(20, 5)])
    assert out[0][1]["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    b = out[1][1]
    assert b["reason_codes"] == ["ACCOUNT_FROZEN"] and b.get("facts", {}) == {}


async def test_rules_update_facts_follow_and_history_before_update(client, compiler):
    """Scenario K: a feature first read after RULES_UPDATE still counts events from before it."""
    r1 = reader(compiler, ["txn.hour"])
    r2 = reader(compiler, ["f.out_count_30m", "f.mins_since_sim_swap"])
    out = await night(client, rs(("R-1", 1, r1)),
                      [SIM(0), TR(60, 100), TR(120, 100),
                       E("RULES_UPDATE", 180, rules=rs(("R-2", 1, r2))), TR(240, 100)])
    assert out[1][1]["facts"] == {"txn.hour": 22}
    assert out[4][1]["facts"] == {"f.out_count_30m": 2, "f.mins_since_sim_swap": 4}


async def test_received_at_never_changes_facts(client, compiler):
    names = ["f.out_count_10m", "f.out_sum_15m", "f.mins_since_out", "txn.hour", "f.card_max_120m"]
    evs = [TR(0, 100), TR(600, 200)]
    late = [dict(e) for e in evs]
    late[0]["received_at"] = T(5000)
    late[1]["received_at"] = T(9000)                 # arrival far later; ts unchanged
    f1 = await facts_of(client, compiler, names, evs)
    f2 = await facts_of(client, compiler, names, late)
    assert f1 == f2 == {"f.out_count_10m": 1, "f.out_sum_15m": 100, "f.mins_since_out": 10, "txn.hour": 22,
                        "f.card_max_120m": None}


async def test_feature_filters(client, compiler):
    names = ["f.out_new_sum_90m", "f.dev_big_60m", "f.cust_amt_60m", "f.dev_people_60m", "f.small_card_10m",
             "f.dev_fail_30m", "f.failed_25m"]
    evs = [TR(10, 1000, first_seen="2026-01-01"), TR(20, 300, first_seen=None), TR(30, 9999),
           TR(40, 10000, acct="A-2", c="C-2", device="D-1"), CO(50, 20000), LOGIN(60, True), LOGIN(70, False),
           LOGIN(80, False, c="C-3", device="D-1"), TR(90, 5, acct="A-3", c="C-3", device="D-9"),
           CARD(100, 100), CARD(110, 101)]
    f = await facts_of(client, compiler, names, evs + [TR(200, 1)])
    # new-payee sum: 300 only; big on D-1: the 10000 by A-2 (cash-out has no device); cust C-1 transfers:
    # 1000+300+9999 (logins have no amount); people on D-1: C-1, C-2, C-3; small card: current TR has no card
    assert f == {"f.out_new_sum_90m": 300, "f.dev_big_60m": 1, "f.cust_amt_60m": 11299, "f.dev_people_60m": 3,
                 "f.small_card_10m": None, "f.dev_fail_30m": 2, "f.failed_25m": 1}
    f = await facts_of(client, compiler, ["f.small_card_10m"], [CARD(10, 100), CARD(20, 101), CARD(30, 1),
                                                              CARD(40, 1, card="K-2"), CARD(50, 50)])
    assert f == {"f.small_card_10m": 2}


async def test_given_up_event_not_in_history(client, compiler):
    rd = reader(compiler, ["f.failed_logins_60m", "f.out_count_30m"])
    sid = "AUD-RF-" + uuid.uuid4().hex[:12]
    start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": T(0), "received_at": T(0),
             "config": {"night_start": T(0), "night_end": T(330 * 60), "hold_capacity_per_hour": 5,
                        "gap_timeout_ms": 300, "accounts": [{"account_id": "A-1", "customer_id": "C-1",
                                                             "balance": 100000}],
                        "rules": rs(("R-READ", 1, rd))}}
    assert (await post(client, start))[0] == 200
    lost = dict(LOGIN(10, False), session_id=sid, seq=2)
    st3, _ = await post(client, dict(TR(20, 100), session_id=sid, seq=3))    # waits for seq 2, then gives up
    assert st3 == 200
    st2, _ = await post(client, lost)                                           # late copy of the given-up seq
    st, b = await post(client, dict(TR(30, 100), session_id=sid, seq=4))
    assert st == 200 and b["facts"] == {"f.failed_logins_60m": 0, "f.out_count_30m": 1}


async def test_balance_internal_credit_and_held_internal(client, compiler):
    hold = "AUDIT HOLD 3000 " + uuid.uuid4().hex
    compiler.register(hold, compiled(LEAF("event.amount", "eq", 3000), "HOLD", "MULE_ACTIVITY"))
    rd = reader(compiler, ["account.balance"])
    internal = TR(10, 1000, payee="A-2")
    internal["rail"] = "INTERNAL"
    held = TR(20, 3000, payee="A-2")
    held["rail"] = "INTERNAL"
    out = await night(client, rs(("R-H", 1, hold), ("R-READ", 2, rd)),
                      [internal, held, TR(30, 1, acct="A-2", c="C-2"),
                       E("ANALYST_VERDICT", 40, ref_seq=3, verdict="LEGIT"), TR(50, 1, acct="A-2", c="C-2")],
                      accounts=[("A-1", "C-1", 100000), ("A-2", "C-2", 50000)])
    assert out[1][1]["decision"] == "HOLD"
    assert out[2][1]["facts"]["account.balance"] == 51000     # approved internal credited, held one not yet
    assert out[4][1]["facts"]["account.balance"] == 53999     # 51000 - 1 + 3000 captured


async def test_confirmed_fraud_whatever_decision_and_only_transfers(client, compiler):
    rd = reader(compiler, ["counterparty.confirmed_fraud"])
    out = await night(client, rs(("R-READ", 1, rd)),
                      [TR(10, 999999, payee="X-9"),                       # declined: insufficient funds
                       E("ANALYST_VERDICT", 20, ref_seq=2, verdict="FRAUD"),
                       TR(30, 100, payee="X-8"),
                       E("ANALYST_VERDICT", 40, ref_seq=4, verdict="LEGIT"),
                       TR(50, 100, payee="X-9"), TR(60, 100, payee="X-8")],
                      accounts=[("A-1", "C-1", 1000)])
    assert out[0][1]["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert out[4][1]["facts"]["counterparty.confirmed_fraud"] is True
    assert out[5][1]["facts"]["counterparty.confirmed_fraud"] is False


async def test_hold_capacity_keeps_matched_rules_and_facts(client, compiler):
    h = _reg(compiler, ALWAYS, "HOLD", "MULE_ACTIVITY")
    rd = reader(compiler, ["f.out_count_10m"])
    sid_rules = rs(("R-H", 1, h), ("R-READ", 2, rd))
    out = await night(client, sid_rules, [TR(10 + i, 10) for i in range(6)])
    b = out[5][1]
    assert b["decision"] == "APPROVE" and b["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert b["matched_rules"] == ["R-H"] and b["facts"] == {"f.out_count_10m": 5}


async def test_undefined_names_read_missing_end_to_end(client, compiler):
    neg = _reg(compiler, {"not": LEAF("f.risk_score", "gt", 50)}, "HOLD", "MULE_ACTIVITY")
    neq = _reg(compiler, LEAF("f.out_count_45m", "neq", 3), "DECLINE", "ACCOUNT_TAKEOVER")
    nin = _reg(compiler, LEAF("event.merchant.category", "not_in", ["GROCERY"]), "DECLINE", "CARD_TESTING")
    out = await night(client, rs(("R-1", 1, neg), ("R-2", 2, neq), ("R-3", 3, nin)), [TR(10, 100), TR(20, 100)])
    b = out[1][1]
    assert b["decision"] == "HOLD" and b["matched_rules"] == ["R-1"] and b["reason_codes"] == ["MULE_ACTIVITY"]
    assert all(v is None for v in b.get("facts", {}).values())    # undefined names: left out or null


_TRM = lambda: TR(10, 1000, memo="hi")  # noqa: E731
EVENT_FIELD_CASES = [
    ("event.type", _TRM, "TRANSFER"), ("event.amount", _TRM, 1000), ("event.account_id", _TRM, "A-1"),
    ("event.customer.id", _TRM, "C-1"), ("event.customer.segment", _TRM, "SALARIED"),
    ("event.customer.age_band", _TRM, "26-35"), ("event.customer.account_age_days", _TRM, 1000),
    ("event.customer.last_active_days", _TRM, 1), ("event.customer.avg_monthly_out", _TRM, 30000),
    ("event.customer.home_geo", _TRM, "Dhaka"), ("event.geo", _TRM, "Dhaka"), ("event.device_id", _TRM, "D-1"),
    ("event.rail", _TRM, "NPSB"), ("event.memo", _TRM, "hi"), ("event.counterparty.account_id", _TRM, "X-9"),
    ("event.counterparty.bank", _TRM, "B"), ("event.counterparty.name", _TRM, "P"),
    ("event.counterparty.first_seen", _TRM, "2026-01-01"), ("event.agent_id", lambda: CO(10), "AG-1"),
    ("event.card_id", lambda: CARD(10), "K-1"), ("event.merchant.id", lambda: CARD(10), "M-1"),
    ("event.merchant.category", lambda: CARD(10), "GROCERY"), ("event.merchant.country", lambda: CARD(10), "BD"),
    ("event.entry_mode", lambda: CARD(10), "ONLINE"), ("event.biller_category", lambda: BILL(10), "ELECTRICITY"),
] + [(n, _TRM, "MISSING") for n in ("event.source", "event.source_country", "event.success", "event.old_device_id",
                                     "event.new_device_id", "event.method", "event.beneficiary.account_id",
                                     "event.beneficiary.bank", "event.beneficiary.name", "event.ref_seq",
                                     "event.verdict")]


@pytest.mark.parametrize("name,build,value", EVENT_FIELD_CASES, ids=[c[0] for c in EVENT_FIELD_CASES])
async def test_event_fields(client, compiler, name, build, value):
    when = LEAF(name, "is_missing", None) if value == "MISSING" else LEAF(name, "eq", value)
    hit = _reg(compiler, when, "HOLD", "MULE_ACTIVITY")
    out = await night(client, rs(("R-1", 1, hit)), [build()])
    b = out[0][1]
    assert b["decision"] == "HOLD" and b["matched_rules"] == ["R-1"]
    assert name not in b.get("facts", {})
    if value != "MISSING":     # strict type: the string form of a number / other type never matches
        wrong = str(value) if isinstance(value, int) else [value]
        miss = _reg(compiler, LEAF(name, "eq", wrong), "HOLD", "MULE_ACTIVITY")
        out = await night(client, rs(("R-1", 1, miss)), [build()])
        assert out[0][1]["matched_rules"] == []


async def test_last_memo_empty_and_null(client, compiler):
    f = await facts_of(client, compiler, ["f.last_memo", "f.last_out_memo"], [TR(10, memo=""), TR(20)])
    assert f == {"f.last_memo": "", "f.last_out_memo": ""}             # "" is present
    f = await facts_of(client, compiler, ["f.last_memo", "f.last_out_memo"], [TR(10, memo="x"), TR(15, memo=None),
                                                                             TR(20)])
    assert f == {"f.last_memo": None, "f.last_out_memo": None}


async def test_big_integer_sums_exact(client, compiler):
    big = 2 ** 60 + 3
    rd = reader(compiler, ["f.out_sum_30m", "f.out_sum_30m_inc", "f.tr_max_60m", "account.balance"])
    out = await night(client, rs(("R-READ", 1, rd)), [TR(10, big), TR(20, big)], accounts=[("A-1", "C-1", 2 ** 62)])
    assert out[1][1]["facts"] == {"f.out_sum_30m": big, "f.out_sum_30m_inc": 2 * big, "f.tr_max_60m": big,
                                  "account.balance": 2 ** 62 - big}


async def test_duplicate_with_other_received_at_counts_once(client, compiler):
    rd = reader(compiler, ["f.failed_logins_60m"])
    sid = "AUD-RF-" + uuid.uuid4().hex[:12]
    start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": T(0), "received_at": T(0),
             "config": {"night_start": T(0), "night_end": T(330 * 60), "hold_capacity_per_hour": 5,
                        "gap_timeout_ms": 1500, "accounts": [{"account_id": "A-1", "customer_id": "C-1",
                                                              "balance": 100000}], "rules": rs(("R-READ", 1, rd))}}
    assert (await post(client, start))[0] == 200
    lg = dict(LOGIN(10, False), session_id=sid, seq=2)
    assert (await post(client, lg))[0] == 200
    assert (await post(client, dict(lg, received_at=T(40))))[0] == 200
    st, b = await post(client, dict(TR(60), session_id=sid, seq=3))
    assert st == 200 and b["facts"] == {"f.failed_logins_60m": 1}


async def test_matched_approve_none_reason(client, compiler):
    a = _reg(compiler, ALWAYS, "APPROVE", "NONE")
    out = await night(client, rs(("R-A", 1, a), default=("HOLD", "MULE_ACTIVITY")), [TR(10, 100)])
    b = out[0][1]
    assert (b["decision"], b["reason_codes"], b["matched_rules"]) == ("APPROVE", ["NONE"], ["R-A"])
