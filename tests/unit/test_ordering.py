"""Ordering, gaps, duplicates, 409s, bursts and isolation (PS §6, §8.4)."""

import asyncio
import random

from app.main import app
from app.session import SessionManager
from tests.unit.helpers import login, post, start, transfer


async def test_out_of_order_events_are_applied_in_seq_order(client):
    await post(client, start("S1"))
    r3, r2 = await asyncio.gather(post(client, login("S1", 3, 2)), post(client, login("S1", 2, 1)))
    assert r2[0] == r3[0] == 200
    session = app.state.manager.sessions["S1"]
    assert [e["seq"] for e in session.history] == [1, 2, 3]


async def test_duplicates_get_the_first_answer_and_mismatch_is_409(client):
    await post(client, start("S2"))
    first = await post(client, transfer("S2", 2, 1, 1000))
    again = await post(client, transfer("S2", 2, 1, 1000))
    assert first == again and first[1]["balance_after"] == 99000
    assert await post(client, transfer("S2", 2, 1, 999)) == (409, {"error": "PAYLOAD_MISMATCH"})
    dup_start = await post(client, start("S2"))
    assert dup_start[0] == 200 and dup_start[1]["decision"] == "ACK"


async def test_duplicate_with_other_received_at_is_still_a_duplicate(client):
    await post(client, start("S3"))
    ev = transfer("S3", 2, 1, 1000)
    first = await post(client, ev)
    later = dict(ev, received_at="2026-12-10T23:59:59+06:00")
    assert await post(client, later) == first


async def test_pending_duplicates_share_one_answer(client):
    await post(client, start("S4", gap_ms=3000))
    task_a = asyncio.create_task(post(client, transfer("S4", 3, 2, 500)))
    task_b = asyncio.create_task(post(client, transfer("S4", 3, 2, 500)))
    await asyncio.sleep(0.05)
    await post(client, login("S4", 2, 1))
    a, b = await asyncio.gather(task_a, task_b)
    assert a == b and a[1]["balance_after"] == 99500


async def test_lost_event_is_given_up_then_late_copy_is_stale(client):
    await post(client, start("S5", gap_ms=200))
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    status, body = await post(client, transfer("S5", 3, 2, 500))   # seq 2 never arrives in time
    waited = loop.time() - t0
    assert status == 200 and body["balance_after"] == 99500
    assert 0.15 <= waited < 1.0
    assert await post(client, login("S5", 2, 1)) == (409, {"error": "STALE_SEQ"})
    assert await post(client, login("S5", 2, 1)) == (409, {"error": "STALE_SEQ"})


async def test_invalid_event_does_not_take_its_turn(client):
    await post(client, start("S6", gap_ms=3000))
    bad = transfer("S6", 2, 1, 0)
    assert (await post(client, bad))[0] == 400
    waiting = asyncio.create_task(post(client, transfer("S6", 3, 2, 100)))
    await asyncio.sleep(0.05)
    assert not waiting.done()                                       # still waiting for seq 2
    ok = await post(client, transfer("S6", 2, 1, 50))
    assert ok[1]["balance_after"] == 99950
    assert (await waiting)[1]["balance_after"] == 99850


async def test_burst_on_one_account_never_overspends(client):
    await post(client, start("S7", accounts=[("A-1", "C-1", 10000)]))
    events = [transfer("S7", seq, seq, 1000) for seq in range(2, 32)]
    random.Random(7).shuffle(events)
    results = await asyncio.gather(*(post(client, e) for e in events))
    by_seq = {e["seq"]: r[1] for e, r in zip(events, results)}
    approved = sorted(s for s, b in by_seq.items() if b["decision"] == "APPROVE")
    declined = [s for s, b in by_seq.items() if b["reason_codes"] == ["INSUFFICIENT_FUNDS"]]
    assert approved == list(range(2, 12)) and len(declined) == 20
    assert by_seq[31]["balance_after"] == 0


async def test_nights_are_isolated(client):
    await asyncio.gather(post(client, start("SA")), post(client, start("SB")))
    a, b = await asyncio.gather(post(client, transfer("SA", 2, 1, 70000)), post(client, transfer("SB", 2, 1, 1000)))
    assert a[1]["balance_after"] == 30000 and b[1]["balance_after"] == 99000


async def test_unknown_session_before_start(client):
    assert await post(client, transfer("NOPE", 2, 1, 1)) == (400, {"error": "UNKNOWN_SESSION"})


async def test_slow_burst_extends_the_gap_wait(client, compiler):
    """While events of the night keep arriving, a missing seq is not given up too early (D7)."""
    app.state.manager = SessionManager(compiler, 7.0, 7200, gap_grace_s=0.0, gap_quiet_s=0.3, gap_max_s=1.5)
    await post(client, start("SQ1", gap_ms=200))
    tasks = []
    for seq in (3, 4, 5):                                   # seq 2 is late; base wait alone (0.2 s) would give it up
        tasks.append(asyncio.create_task(post(client, transfer("SQ1", seq, seq, 100))))
        await asyncio.sleep(0.15)
    late = await post(client, login("SQ1", 2, 1))           # arrives ~0.45 s after seq 3
    results = await asyncio.gather(*tasks)
    assert late[0] == 200 and all(r[0] == 200 for r in results)
    assert [e["seq"] for e in app.state.manager.sessions["SQ1"].history] == [1, 2, 3, 4, 5]


async def test_gap_wait_is_capped_even_with_traffic(client, compiler):
    app.state.manager = SessionManager(compiler, 7.0, 7200, gap_grace_s=0.0, gap_quiet_s=0.3, gap_max_s=0.8)
    await post(client, start("SQ2", gap_ms=200))
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    waiting = asyncio.create_task(post(client, transfer("SQ2", 3, 2, 100)))
    extra, nxt = [], 4
    while not waiting.done() and loop.time() - t0 < 2.0:   # keep the night busy with NEW events (ORD-01)
        extra.append(asyncio.create_task(client.post("/decide", json=transfer("SQ2", nxt, nxt, 100))))
        nxt += 1
        await asyncio.sleep(0.1)
    status, _ = await waiting
    await asyncio.gather(*extra)
    assert status == 200 and 0.7 <= loop.time() - t0 < 1.3   # gave up at the cap, not later


async def test_deadline_guard_drops_an_out_of_time_event_without_effect(client, compiler):
    """An event that cannot be answered within its budget changes nothing (the grader ignores it)."""
    app.state.manager = SessionManager(compiler, budget_s=0.3, ttl_s=7200)
    await post(client, start("DG1", gap_ms=1000))
    status, body = await post(client, transfer("DG1", 3, 2, 500))      # seq 2 missing: waits past its budget
    assert status == 503 and body == {"error": "TIMEOUT"}
    await asyncio.sleep(0.9)                                           # the gap gives up seq 2; seq 3 is dropped
    _, nxt = await post(client, transfer("DG1", 4, 3, 100))
    assert nxt["balance_after"] == 99900                               # seq 3's 500 was never debited
    session = app.state.manager.sessions["DG1"]
    assert [e["seq"] for e in session.history] == [1, 4]


async def test_duplicates_do_not_extend_the_gap_wait(client, compiler):
    """ORD-01: only NEW events keep a gap open; duplicate traffic must not stretch it to the cap."""
    app.state.manager = SessionManager(compiler, 7.0, 7200, gap_grace_s=0.0, gap_quiet_s=0.3, gap_max_s=2.0)
    await post(client, start("SQ3", gap_ms=200))
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    waiting = asyncio.create_task(post(client, transfer("SQ3", 3, 2, 100)))
    dups = []
    while not waiting.done() and loop.time() - t0 < 2.5:
        dups.append(asyncio.create_task(client.post("/decide", json=transfer("SQ3", 3, 2, 100))))
        await asyncio.sleep(0.05)
    status, _ = await waiting
    await asyncio.gather(*dups)
    assert status == 200 and loop.time() - t0 < 0.6        # base 0.2 s + quiet 0.3 s, not the 2.0 s cap
