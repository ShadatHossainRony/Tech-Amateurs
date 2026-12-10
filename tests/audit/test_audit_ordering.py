"""Audit: ordering, gaps, stale events, idempotency, payload mismatch, rush hour, isolation (PS §6, §8.4).

Expected values are derived by hand from docs/SPEC.md (PS §6, §10) and design decision D6/D7, never from app code.
"""

from __future__ import annotations

import asyncio
import json
import random
import time

import pytest

from tests.unit.helpers import (LEAF, compiled, env, login, ruleset, salary, sim_swap, start, transfer,
                                verdict)

# ---- rules (registered with the stand-in compiler) -------------------------------------------------

WATCH_OUT = "AUDIT-ORD: watch outgoing count (never matches)"
WATCH_SIM = "AUDIT-ORD: watch sim swap minutes (never matches)"
DECLINE_ALL = "AUDIT-ORD: decline every money-out as account takeover"
HOLD_10K = "AUDIT-ORD: hold exactly 10000 as account takeover"
DECLINE_FRAUD_PAYEE = "AUDIT-ORD: decline confirmed fraud payees as mule activity"
DECLINE_BIG_FREEZE = "AUDIT-ORD: decline 50000 or more and freeze"
HOLD_ALL = "AUDIT-ORD: hold everything"


@pytest.fixture(autouse=True)
def _rules(compiler):
    compiler.register(WATCH_OUT, compiled(LEAF("f.out_count_10m", "gte", 10 ** 9), "DECLINE", "ACCOUNT_TAKEOVER"))
    compiler.register(WATCH_SIM, compiled(LEAF("f.mins_since_sim_swap", "lt", -1), "DECLINE", "ACCOUNT_TAKEOVER"))
    compiler.register(DECLINE_ALL, compiled(LEAF("event.amount", "gte", 1), "DECLINE", "ACCOUNT_TAKEOVER"))
    compiler.register(HOLD_10K, compiled(LEAF("event.amount", "eq", 10000), "HOLD", "ACCOUNT_TAKEOVER"))
    compiler.register(DECLINE_FRAUD_PAYEE, compiled(LEAF("counterparty.confirmed_fraud", "eq", True),
                                                    "DECLINE", "MULE_ACTIVITY", stop=True))
    compiler.register(DECLINE_BIG_FREEZE, compiled(LEAF("event.amount", "gte", 50000), "DECLINE",
                                                   "ACCOUNT_TAKEOVER", freeze=True, stop=True))
    compiler.register(HOLD_ALL, compiled({"all": []}, "HOLD", "ACCOUNT_TAKEOVER"))


def prod_manager(compiler):
    from app.main import app
    from app.session import SessionManager
    app.state.manager = SessionManager(compiler, 7.0, 7200, gap_grace_s=0.5, gap_quiet_s=1.0, gap_max_s=4.0)


async def raw(client, ev: dict) -> tuple[int, bytes, float]:
    t0 = time.perf_counter()
    r = await client.post("/decide", content=json.dumps(ev).encode())
    return r.status_code, r.content, time.perf_counter() - t0


async def post(client, ev: dict) -> tuple[int, dict]:
    r = await client.post("/decide", json=ev)
    return r.status_code, r.json()


async def wave(client, evs: list[dict], stagger: float = 0.005) -> list[tuple[int, bytes, float]]:
    """Deliver concurrently (in the given order, small stagger), never awaiting one before sending the next."""
    tasks = []
    for e in evs:
        tasks.append(asyncio.create_task(raw(client, e)))
        await asyncio.sleep(stagger)
    return await asyncio.gather(*tasks)


def js(b: bytes) -> dict:
    return json.loads(b)


def rules_update(sid, seq, minute, rs):
    return env(sid, seq, "RULES_UPDATE", minute, rules=rs)


def end(sid, seq, minute):
    return env(sid, seq, "SESSION_END", minute)


async def probe_balance(client, sid, seq, minute, account="A-1") -> int:
    """A 1-taka salary credit always APPROVEs and reports the available balance (+1)."""
    s, b = await post(client, salary(sid, seq, minute, 1, account=account))
    assert s == 200, b
    return b["balance_after"] - 1


# =========================== ORDERING ===============================================================

async def test_reverse_two(client):
    sid = "ORD-rev2"
    await post(client, start(sid, rules=ruleset(("W", 1, WATCH_OUT)), gap_ms=300))
    r = await wave(client, [transfer(sid, 3, 2, 10000), transfer(sid, 2, 1, 20000)])
    b3, b2 = js(r[0][1]), js(r[1][1])
    assert b2["balance_after"] == 80000 and b3["balance_after"] == 70000
    assert b2["facts"]["f.out_count_10m"] == 0 and b3["facts"]["f.out_count_10m"] == 1


async def test_reverse_three(client):
    sid = "ORD-rev3"
    await post(client, start(sid, rules=ruleset(("W", 1, WATCH_OUT)), gap_ms=300))
    r = await wave(client, [transfer(sid, 4, 3, 3000), transfer(sid, 3, 2, 2000), transfer(sid, 2, 1, 1000)])
    bodies = {4: js(r[0][1]), 3: js(r[1][1]), 2: js(r[2][1])}
    assert [bodies[s]["balance_after"] for s in (2, 3, 4)] == [99000, 97000, 94000]
    assert [bodies[s]["facts"]["f.out_count_10m"] for s in (2, 3, 4)] == [0, 1, 2]


async def test_reverse_thirty(client):
    sid = "ORD-rev30"
    await post(client, start(sid, rules=ruleset(("W", 1, WATCH_OUT)), gap_ms=300))
    evs = [transfer(sid, s, 0.2 * s, 1000) for s in range(2, 32)]
    r = await wave(client, list(reversed(evs)), stagger=0.002)
    by_seq = {e["seq"]: js(x[1]) for e, x in zip(reversed(evs), r)}
    for s in range(2, 32):
        assert by_seq[s]["decision"] == "APPROVE"
        assert by_seq[s]["balance_after"] == 100000 - 1000 * (s - 1), s
        assert by_seq[s]["facts"]["f.out_count_10m"] == s - 2, s


async def test_random_order_mixed_money_and_non_money(client):
    sid = "ORD-rand"
    await post(client, start(sid, rules=ruleset(("W", 1, WATCH_OUT)), gap_ms=300))
    evs, expected, bal, outs = [], {}, 100000, 0
    for s in range(2, 26):
        m = 0.3 * s
        if s % 4 == 0:
            evs.append(login(sid, s, m))
        elif s % 4 == 1:
            evs.append(salary(sid, s, m, 700)); bal += 700; expected[s] = (bal, None)
        else:
            evs.append(transfer(sid, s, m, 1100)); bal -= 1100; expected[s] = (bal, outs); outs += 1
    rnd = random.Random(7)
    shuffled = evs[:]
    rnd.shuffle(shuffled)
    r = await wave(client, shuffled, stagger=0.003)
    by_seq = {e["seq"]: (st, js(b)) for e, (st, b, _) in zip(shuffled, r)}
    for s, (b, oc) in expected.items():
        assert by_seq[s][0] == 200 and by_seq[s][1]["balance_after"] == b, s
        if oc is not None:
            assert by_seq[s][1]["facts"]["f.out_count_10m"] == oc, s
    for s in range(4, 26, 4):
        assert by_seq[s][1] == {"decision": "ACK"} or by_seq[s][1].get("decision") == "ACK"


async def test_rules_update_arrives_before_earlier_transfers(client):
    sid = "ORD-ru"
    await post(client, start(sid, gap_ms=300))
    evs = [rules_update(sid, 4, 3, ruleset(("D", 1, DECLINE_ALL))), transfer(sid, 5, 4, 1000),
           transfer(sid, 2, 1, 1000), transfer(sid, 3, 2, 1000)]
    r = await wave(client, evs)
    b = {e["seq"]: js(x[1]) for e, x in zip(evs, r)}
    assert b[2]["decision"] == "APPROVE" and b[3]["decision"] == "APPROVE"
    assert b[3]["balance_after"] == 98000
    assert b[5]["decision"] == "DECLINE" and b[5]["balance_after"] == 98000


async def test_verdict_arrives_before_its_transfer(client):
    sid = "ORD-vb"
    await post(client, start(sid, rules=ruleset(("F", 1, DECLINE_FRAUD_PAYEE), ("H", 2, HOLD_10K)), gap_ms=300))
    evs = [verdict(sid, 3, 2, 2, "FRAUD"), transfer(sid, 2, 1, 10000, payee="X-BAD")]
    r = await wave(client, evs)
    assert js(r[1][1])["decision"] == "HOLD" and js(r[1][1])["balance_after"] == 90000
    assert await probe_balance(client, sid, 4, 3) == 100000          # FRAUD released the hold
    s, b = await post(client, transfer(sid, 5, 4, 500, payee="X-BAD"))
    assert b["decision"] == "DECLINE" and b["reason_codes"] == ["MULE_ACTIVITY"]


async def test_session_end_arrives_first(client):
    sid = "ORD-endfirst"
    await post(client, start(sid, gap_ms=300))
    evs = [end(sid, 4, 3), transfer(sid, 3, 2, 2000), transfer(sid, 2, 1, 1000)]
    r = await wave(client, evs)
    assert r[0][0] == 200 and js(r[0][1])["decision"] == "ACK"
    assert js(r[2][1])["balance_after"] == 99000 and js(r[1][1])["balance_after"] == 97000


# =========================== GAPS (production gap settings) =========================================

async def _gap_wait(client, compiler, sid, received: list[int]) -> tuple[list, float]:
    prod_manager(compiler)
    await post(client, start(sid))
    t0 = time.perf_counter()
    r = await wave(client, [transfer(sid, s, s * 0.1, 100) for s in received], stagger=0.002)
    return r, time.perf_counter() - t0


@pytest.mark.parametrize("missing", [1, 7, 20])
async def test_gap_consecutive_single_combined_wait(client, compiler, missing):
    sid = f"ORD-gap{missing}"
    r, total = await _gap_wait(client, compiler, sid, [2 + missing])
    print(f"gap of {missing}: gave up after {total:.3f}s")
    assert r[0][0] == 200
    assert 1.5 <= total <= 2.6, total


async def test_gap_large_jump_1_to_50(client, compiler):
    r, total = await _gap_wait(client, compiler, "ORD-jump", [50])
    print(f"jump 1->50: {total:.3f}s")
    assert r[0][0] == 200 and 1.5 <= total <= 2.6
    s, b = await post(client, transfer("ORD-jump", 25, 2.5, 100))
    assert s == 409 and b == {"error": "STALE_SEQ"}


async def test_gap_non_consecutive(client, compiler):
    sid = "ORD-noncons"
    r, total = await _gap_wait(client, compiler, sid, [2, 5, 7, 10])
    print(f"non-consecutive gaps: {total:.3f}s")
    assert all(x[0] == 200 for x in r)
    assert [js(x[1])["balance_after"] for x in r] == [99900, 99800, 99700, 99600]
    assert total <= 2.6, total
    for s in (3, 4, 6, 8, 9):
        st, b = await post(client, transfer(sid, s, s * 0.1, 100))
        assert st == 409 and b == {"error": "STALE_SEQ"}, s


async def test_missing_arrives_just_before_timeout(client, compiler):
    sid = "ORD-justbefore"
    prod_manager(compiler)
    await post(client, start(sid))
    t3 = asyncio.create_task(raw(client, transfer(sid, 3, 2, 2000)))
    await asyncio.sleep(1.4)
    s2 = await raw(client, transfer(sid, 2, 1, 1000))
    s3 = await t3
    assert s2[0] == 200 and js(s2[1])["balance_after"] == 99000
    assert s3[0] == 200 and js(s3[1])["balance_after"] == 97000


async def test_missing_arrives_just_after_timeout_is_stale(client, compiler):
    sid = "ORD-justafter"
    prod_manager(compiler)
    await post(client, start(sid))
    s3 = await raw(client, transfer(sid, 3, 2, 2000))
    print(f"just-after: seq3 answered after {s3[2]:.3f}s")
    assert js(s3[1])["balance_after"] == 98000
    s2 = await raw(client, transfer(sid, 2, 1, 1000))
    assert s2[0] == 409 and js(s2[1]) == {"error": "STALE_SEQ"}
    assert await probe_balance(client, sid, 4, 3) == 98000


async def test_duplicate_future_events_during_gap(client, compiler):
    sid = "ORD-dupgap"
    prod_manager(compiler)
    await post(client, start(sid))
    t0 = time.perf_counter()
    tasks = []
    for i in range(4):
        tasks.append(asyncio.create_task(raw(client, transfer(sid, 3, 2, 2000))))
        await asyncio.sleep(0.25)
    r = await asyncio.gather(*tasks)
    total = time.perf_counter() - t0
    print(f"dups during gap: {total:.3f}s")
    assert len({x[1] for x in r}) == 1 and r[0][0] == 200
    assert js(r[0][1])["balance_after"] == 98000
    assert total <= 4.2
    assert await probe_balance(client, sid, 4, 3) == 98000


async def test_gap_wait_capped_under_constant_traffic(client, compiler):
    """Duplicates every 0.3 s for 6 s: the quiet extension must stop at the 4 s cap (D7)."""
    sid = "ORD-cap"
    prod_manager(compiler)
    await post(client, start(sid))
    first = asyncio.create_task(raw(client, transfer(sid, 3, 2, 2000)))
    others = []
    for _ in range(20):
        await asyncio.sleep(0.3)
        others.append(asyncio.create_task(raw(client, transfer(sid, 3, 2, 2000))))
    r = await first
    print(f"cap under traffic: {r[2]:.3f}s")
    assert r[0] == 200 and r[2] <= 4.3
    await asyncio.gather(*others)


async def test_gap_timer_fires_as_missing_arrives(client):
    """Missing seq arrives around the instant the 200 ms timer fires: either processed in order or STALE,
    and the ledger must agree with the answers."""
    sid = "ORD-race"
    await post(client, start(sid, gap_ms=200))
    t3 = asyncio.create_task(raw(client, transfer(sid, 3, 2, 2000)))
    await asyncio.sleep(0.2)
    s2 = await raw(client, transfer(sid, 2, 1, 1000))
    s3 = await t3
    bal = await probe_balance(client, sid, 4, 3)
    if s2[0] == 200:
        assert js(s2[1])["balance_after"] == 99000 and js(s3[1])["balance_after"] == 97000 and bal == 97000
    else:
        assert js(s2[1]) == {"error": "STALE_SEQ"} and js(s3[1])["balance_after"] == 98000 and bal == 98000


# =========================== STALE ==================================================================

async def test_stale_rules_update_does_not_replace_rules(client):
    sid = "ORD-stale-ru"
    await post(client, start(sid, gap_ms=100))
    s3, b3 = await post(client, transfer(sid, 3, 2, 1000))
    assert b3["decision"] == "APPROVE"
    s, b = await post(client, rules_update(sid, 2, 1, ruleset(("D", 1, DECLINE_ALL))))
    assert s == 409 and b == {"error": "STALE_SEQ"}
    await asyncio.sleep(0.2)
    s4, b4 = await post(client, transfer(sid, 4, 3, 1000))
    assert b4["decision"] == "APPROVE" and b4["balance_after"] == 98000


async def test_stale_sim_swap_changes_nothing(client):
    sid = "ORD-stale-sim"
    await post(client, start(sid, rules=ruleset(("W", 1, WATCH_SIM)), gap_ms=100))
    s3, b3 = await post(client, transfer(sid, 3, 2, 1000))
    assert b3["facts"]["f.mins_since_sim_swap"] is None
    s, b = await post(client, sim_swap(sid, 2, 1))
    assert s == 409 and b == {"error": "STALE_SEQ"}
    s4, b4 = await post(client, transfer(sid, 4, 10, 1000))
    assert b4["facts"].get("f.mins_since_sim_swap") is None


async def test_stale_transfer_no_debit(client):
    sid = "ORD-stale-tx"
    await post(client, start(sid, gap_ms=100))
    await post(client, transfer(sid, 3, 2, 1000))
    s, b = await post(client, transfer(sid, 2, 1, 50000))
    assert s == 409 and b == {"error": "STALE_SEQ"}
    assert await probe_balance(client, sid, 4, 3) == 99000


async def test_stale_verdict_no_release_no_fraud_mark(client):
    sid = "ORD-stale-v"
    await post(client, start(sid, rules=ruleset(("F", 1, DECLINE_FRAUD_PAYEE), ("H", 2, HOLD_10K)), gap_ms=100))
    s2, b2 = await post(client, transfer(sid, 2, 1, 10000, payee="X-BAD"))
    assert b2["decision"] == "HOLD" and b2["balance_after"] == 90000
    s4, b4 = await post(client, salary(sid, 4, 3, 1))                 # seq 3 (verdict) missing -> given up
    assert b4["balance_after"] == 90001
    s, b = await post(client, verdict(sid, 3, 2, 2, "FRAUD"))
    assert s == 409 and b == {"error": "STALE_SEQ"}
    assert await probe_balance(client, sid, 5, 4) == 90001            # not released
    s6, b6 = await post(client, transfer(sid, 6, 5, 500, payee="X-BAD"))
    assert b6["decision"] == "APPROVE"                                 # payee not marked


# =========================== DUPLICATES =============================================================

async def test_duplicates_every_type_after_completion(client):
    sid = "ORD-dup-all"
    st = start(sid, rules=ruleset(("H", 2, HOLD_10K)), gap_ms=300)
    evs = [st, transfer(sid, 2, 1, 10000), login(sid, 3, 2), rules_update(sid, 4, 3, ruleset(("D", 1, DECLINE_ALL))),
           verdict(sid, 5, 4, 2, "LEGIT"), salary(sid, 6, 5, 1)]
    firsts = [await raw(client, e) for e in evs]
    assert js(firsts[1][1])["decision"] == "HOLD"
    assert js(firsts[5][1])["balance_after"] == 90001
    e7 = end(sid, 7, 6)
    f7 = await raw(client, e7)
    for e, f in zip(evs + [e7], firsts + [f7]):
        d = await raw(client, e)
        assert (d[0], d[1]) == (f[0], f[1]), e["type"]
    # SESSION_START duplicate must not reset the ledger; verdict duplicate must not capture twice.
    st2, b2 = await post(client, salary(sid, 6, 5, 1))
    assert b2["balance_after"] == 90001


async def test_duplicate_before_completion_and_while_waiting_for_gap(client):
    sid = "ORD-dup-pend"
    await post(client, start(sid, gap_ms=300))
    r = await wave(client, [transfer(sid, 3, 2, 2000), transfer(sid, 3, 2, 2000), transfer(sid, 3, 2, 2000)])
    assert len({(x[0], x[1]) for x in r}) == 1 and js(r[0][1])["balance_after"] == 98000
    assert await probe_balance(client, sid, 4, 3) == 98000


async def test_duplicate_after_rule_replacement_balance_change_and_freeze(client):
    sid = "ORD-dup-later"
    await post(client, start(sid, rules=ruleset(("B", 1, DECLINE_BIG_FREEZE)), gap_ms=300))
    e2 = transfer(sid, 2, 1, 1000)
    f2 = await raw(client, e2)
    assert js(f2[1])["decision"] == "APPROVE" and js(f2[1])["balance_after"] == 99000
    f3 = await raw(client, transfer(sid, 3, 2, 60000))
    assert js(f3[1])["decision"] == "DECLINE" and js(f3[1])["actions"]           # frozen now
    await post(client, salary(sid, 4, 3, 5000))
    await post(client, rules_update(sid, 5, 4, ruleset(("D", 1, DECLINE_ALL))))
    d2 = await raw(client, e2)
    assert (d2[0], d2[1]) == (f2[0], f2[1])
    assert await probe_balance(client, sid, 6, 5) == 104000


async def test_thirty_simultaneous_copies(client):
    sid = "ORD-dup30"
    await post(client, start(sid, gap_ms=300))
    e = transfer(sid, 2, 1, 7000)
    r = await asyncio.gather(*[raw(client, e) for _ in range(30)])
    assert len({(x[0], x[1]) for x in r}) == 1 and js(r[0][1])["balance_after"] == 93000
    # and 30 copies of an event waiting behind a gap
    e4 = transfer(sid, 4, 3, 1000)
    r4 = await asyncio.gather(*[raw(client, e4) for _ in range(30)])
    assert len({(x[0], x[1]) for x in r4}) == 1 and js(r4[0][1])["balance_after"] == 92000
    assert await probe_balance(client, sid, 5, 4) == 92000


# =========================== PAYLOAD_MISMATCH ======================================================

async def test_mismatch_completed_does_not_overwrite(client):
    sid = "ORD-mm-done"
    await post(client, start(sid, gap_ms=300))
    e = transfer(sid, 2, 1, 1000)
    f = await raw(client, e)
    bad = dict(e, amount=2000)
    s, b = await post(client, bad)
    assert s == 409 and b == {"error": "PAYLOAD_MISMATCH"}
    d = await raw(client, e)
    assert (d[0], d[1]) == (f[0], f[1])
    assert await probe_balance(client, sid, 3, 2) == 99000


async def test_mismatch_buffered_and_in_flight(client):
    sid = "ORD-mm-buf"
    await post(client, start(sid, gap_ms=300))
    e3 = transfer(sid, 3, 2, 3000)
    t = asyncio.create_task(raw(client, e3))
    await asyncio.sleep(0.05)
    s, b = await post(client, dict(e3, amount=9999))
    assert s == 409 and b == {"error": "PAYLOAD_MISMATCH"}
    r = await t
    assert r[0] == 200 and js(r[1])["balance_after"] == 97000
    assert await probe_balance(client, sid, 4, 3) == 97000


async def test_mismatch_session_start(client):
    sid = "ORD-mm-start"
    st = start(sid, gap_ms=300)
    await post(client, st)
    other = start(sid, accounts=[("A-1", "C-1", 5)], gap_ms=300)
    s, b = await post(client, other)
    assert s == 409 and b == {"error": "PAYLOAD_MISMATCH"}
    assert await probe_balance(client, sid, 2, 1) == 100000


async def test_key_order_and_received_at_do_not_matter(client):
    sid = "ORD-keyorder"
    await post(client, start(sid, gap_ms=300))
    e = transfer(sid, 2, 1, 1000)
    f = await raw(client, e)
    reordered = {k: e[k] for k in reversed(list(e))}
    reordered["counterparty"] = {k: e["counterparty"][k] for k in reversed(list(e["counterparty"]))}
    reordered["received_at"] = "2026-12-10T22:59:59+06:00"
    d = await raw(client, reordered)
    assert (d[0], d[1]) == (f[0], f[1])
    assert await probe_balance(client, sid, 3, 2) == 99000


# =========================== RUSH HOUR =============================================================

async def test_rush_hour_thirty_withdrawals(client):
    sid = "ORD-rush"
    await post(client, start(sid, gap_ms=300))
    evs = [transfer(sid, s, 0.1 * s, 10000) for s in range(2, 32)]
    sh = evs[:]
    random.Random(3).shuffle(sh)
    r = await asyncio.gather(*[raw(client, e) for e in sh])
    by = {e["seq"]: js(x[1]) for e, x in zip(sh, r)}
    approved = sorted(s for s, b in by.items() if b["decision"] == "APPROVE")
    assert approved == list(range(2, 12))
    for s in range(12, 32):
        assert by[s]["decision"] == "DECLINE" and by[s]["reason_codes"] == ["INSUFFICIENT_FUNDS"]
        assert by[s]["balance_after"] == 0
    assert all(b["balance_after"] >= 0 for b in by.values())
    assert await probe_balance(client, sid, 32, 4) == 0


async def test_rush_hour_mixed_with_duplicates_and_missing(client):
    sid = "ORD-rush-mix"
    await post(client, start(sid, accounts=[("A-1", "C-1", 20000), ("A-2", "C-2", 0)], gap_ms=300))
    evs, bal, exp = [], 20000, {}
    for s in range(2, 32):
        m = 0.1 * s
        if s == 15:
            continue                                           # lost in the wave
        if s % 3 == 0:
            evs.append(salary(sid, s, m, 5000)); bal += 5000; exp[s] = ("APPROVE", bal)
        else:
            e = transfer(sid, s, m, 8000)
            evs.append(e)
            if bal >= 8000:
                bal -= 8000; exp[s] = ("APPROVE", bal)
            else:
                exp[s] = ("DECLINE", bal)
    dups = [dict(e) for e in evs[::4]]
    allv = evs + dups
    random.Random(11).shuffle(allv)
    r = await asyncio.gather(*[raw(client, e) for e in allv])
    seen: dict[int, bytes] = {}
    for e, x in zip(allv, r):
        assert x[0] == 200, (e["seq"], x)
        b = js(x[1])
        assert (b["decision"], b["balance_after"]) == exp[e["seq"]], e["seq"]
        if e["seq"] in seen:
            assert seen[e["seq"]] == x[1]
        seen[e["seq"]] = x[1]
    s, b = await post(client, salary(sid, 15, 1.5, 1))
    assert s == 409 and b == {"error": "STALE_SEQ"}
    assert await probe_balance(client, sid, 32, 4) == bal


# =========================== ISOLATION =============================================================

async def test_isolation_identical_ids(client):
    sids = ["ORD-iso-a", "ORD-iso-b", "ORD-iso-c"]
    balances = {"ORD-iso-a": 100000, "ORD-iso-b": 5000, "ORD-iso-c": 30000}
    rules = {"ORD-iso-a": ruleset(), "ORD-iso-b": ruleset(("D", 1, DECLINE_ALL)), "ORD-iso-c": ruleset(("H", 1, HOLD_ALL))}
    for sid in sids:
        await post(client, start(sid, accounts=[("A-1", "C-1", balances[sid])], rules=rules[sid], gap_ms=300))
    evs = []
    for s in range(2, 8):
        for sid in sids:
            evs.append(transfer(sid, s, s, 1000))
    random.Random(5).shuffle(evs)
    r = await asyncio.gather(*[raw(client, e) for e in evs])
    by = {(e["session_id"], e["seq"]): js(x[1]) for e, x in zip(evs, r)}
    for s in range(2, 8):
        assert by[("ORD-iso-a", s)]["decision"] == "APPROVE"
        assert by[("ORD-iso-a", s)]["balance_after"] == 100000 - 1000 * (s - 1)
        assert by[("ORD-iso-b", s)]["decision"] == "DECLINE" and by[("ORD-iso-b", s)]["balance_after"] == 5000
        # hold capacity 5/hour (PS §10.3): seqs 2..6 HOLD, seq 7 becomes APPROVE / HOLD_CAPACITY_EXCEEDED
        if s <= 6:
            assert by[("ORD-iso-c", s)]["decision"] == "HOLD"
        else:
            assert by[("ORD-iso-c", s)]["decision"] == "APPROVE"
            assert by[("ORD-iso-c", s)]["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
        assert by[("ORD-iso-c", s)]["balance_after"] == 30000 - 1000 * (s - 1)


async def test_gap_in_one_session_does_not_slow_another(client, compiler):
    prod_manager(compiler)
    await post(client, start("ORD-slow"))
    await post(client, start("ORD-fast"))
    stuck = asyncio.create_task(raw(client, transfer("ORD-slow", 3, 2, 100)))
    await asyncio.sleep(0.05)
    t0 = time.perf_counter()
    for s in range(2, 12):
        st, b = await post(client, transfer("ORD-fast", s, s, 100))
        assert st == 200
    took = time.perf_counter() - t0
    print(f"fast session 10 events during other's gap: {took:.3f}s")
    assert took < 0.5 and not stuck.done()
    await stuck


# =========================== EXTRA EDGE CASES ======================================================

async def test_duplicates_do_not_change_state_probe_after(client):
    """Duplicates of START, money, non-money, RULES_UPDATE and VERDICT, then a fresh event proves no state change."""
    from tests.unit.helpers import customer  # noqa: F401
    sid = "ORD-dup-state"
    st = start(sid, rules=ruleset(("H", 2, HOLD_10K)), gap_ms=300)
    evs = [st, transfer(sid, 2, 1, 10000), login(sid, 3, 2), rules_update(sid, 4, 3, ruleset(("D", 1, DECLINE_ALL))),
           verdict(sid, 5, 4, 2, "FRAUD")]
    firsts = [await raw(client, e) for e in evs]
    dups = await asyncio.gather(*[raw(client, e) for e in evs for _ in range(5)])
    for i, e in enumerate(evs):
        for d in dups[i * 5:(i + 1) * 5]:
            assert (d[0], d[1]) == (firsts[i][0], firsts[i][1]), e["type"]
    s, b = await post(client, transfer(sid, 6, 5, 1000))
    assert b["decision"] == "DECLINE"                     # rules not reset by the START duplicate
    assert b["balance_after"] == 100000                   # FRAUD released once; START dup did not reset


async def test_verdict_for_future_seq_has_no_effect(client):
    sid = "ORD-v-future"
    await post(client, start(sid, rules=ruleset(("H", 2, HOLD_10K)), gap_ms=300))
    s, b = await post(client, verdict(sid, 2, 1, 3, "FRAUD"))
    assert s == 200
    s3, b3 = await post(client, transfer(sid, 3, 2, 10000))
    assert b3["decision"] == "HOLD" and b3["balance_after"] == 90000
    assert await probe_balance(client, sid, 4, 3) == 90000


async def test_thirty_concurrent_session_start_copies(client):
    sid = "ORD-start30"
    st = start(sid, gap_ms=300)
    r = await asyncio.gather(*[raw(client, st) for _ in range(30)])
    assert len({(x[0], x[1]) for x in r}) == 1 and r[0][0] == 200
    assert await probe_balance(client, sid, 2, 1) == 100000


async def test_hold_capacity_consumed_in_seq_order_not_arrival(client):
    sid = "ORD-cap-order"
    await post(client, start(sid, rules=ruleset(("H", 1, HOLD_ALL)), capacity=5, gap_ms=300))
    evs = [transfer(sid, s, s, 1000) for s in range(2, 12)]
    sh = list(reversed(evs))
    r = await wave(client, sh, stagger=0.003)
    by = {e["seq"]: js(x[1]) for e, x in zip(sh, r)}
    for s in range(2, 7):
        assert by[s]["decision"] == "HOLD", s
    for s in range(7, 12):
        assert by[s]["decision"] == "APPROVE" and by[s]["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"], s


async def test_internal_credit_applied_before_later_debit_from_receiver(client):
    from tests.unit.helpers import customer
    sid = "ORD-internal"
    await post(client, start(sid, accounts=[("A-1", "C-1", 100000), ("A-2", "C-2", 0)], gap_ms=300))
    e2 = transfer(sid, 2, 1, 5000, payee="A-2", rail="INTERNAL")
    e3 = transfer(sid, 3, 2, 4000, account="A-2", cust=customer("C-2"), device="D-2")
    r = await wave(client, [e3, e2])
    assert js(r[1][1])["decision"] == "APPROVE" and js(r[1][1])["balance_after"] == 95000
    assert js(r[0][1])["decision"] == "APPROVE" and js(r[0][1])["balance_after"] == 1000


async def test_seq_zero_is_invalid_not_stale(client):
    sid = "ORD-seq0"
    await post(client, start(sid, gap_ms=300))
    s, b = await post(client, transfer(sid, 0, 1, 1000))
    assert s == 400 and b == {"error": "INVALID_FIELD"}


async def test_duplicate_with_other_received_at_while_pending(client):
    sid = "ORD-d6-pend"
    await post(client, start(sid, gap_ms=300))
    e = transfer(sid, 3, 2, 1000)
    e_b = dict(e, received_at="2026-12-10T22:40:00+06:00")
    r = await wave(client, [e, e_b])
    assert r[0][0] == 200 and (r[0][0], r[0][1]) == (r[1][0], r[1][1])
    assert await probe_balance(client, sid, 4, 3) == 99000


@pytest.mark.skip(reason="SPEC_AMBIGUOUS: PS §6 says a duplicate has 'same seq, same payload'; whether a copy that "
                         "differs only in received_at is a duplicate (D6) or a PAYLOAD_MISMATCH is not stated")
async def test_received_at_only_difference_is_mismatch_strict_reading(client):
    sid = "ORD-d6-strict"
    await post(client, start(sid, gap_ms=300))
    e = transfer(sid, 2, 1, 1000)
    await post(client, e)
    s, b = await post(client, dict(e, received_at="2026-12-10T22:59:00+06:00"))
    assert s == 409 and b == {"error": "PAYLOAD_MISMATCH"}


async def test_rush_hour_prod_settings_missing_event_latency(client, compiler):
    """30-event wave (stagger up to 100 ms total spread) with seq 9 lost, production gap settings: every answer
    well within 8 s, one combined give-up."""
    prod_manager(compiler)
    sid = "ORD-rush-prod"
    await post(client, start(sid))
    evs = [transfer(sid, s, 0.1 * s, 3000) for s in range(2, 33) if s != 9]
    random.Random(9).shuffle(evs)
    t0 = time.perf_counter()
    r = await wave(client, evs, stagger=0.003)
    total = time.perf_counter() - t0
    print(f"rush prod: wave done after {total:.3f}s, max single {max(x[2] for x in r):.3f}s")
    by = {e["seq"]: js(x[1]) for e, x in zip(evs, r)}
    bal = 100000
    for s in range(2, 33):
        if s == 9:
            continue
        if bal >= 3000:
            bal -= 3000
            assert by[s]["decision"] == "APPROVE" and by[s]["balance_after"] == bal, s
        else:
            assert by[s]["reason_codes"] == ["INSUFFICIENT_FUNDS"] and by[s]["balance_after"] == bal, s
    assert total <= 2.8
