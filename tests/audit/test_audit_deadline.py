"""Audit: deadline guard, slow compile, gaps, cancellation, exceptions, isolation, memory (DL-*)."""

from __future__ import annotations

import asyncio
import time
import tracemalloc

import httpx
import pytest

from app.ledger import Ledger
from app.main import app
from app.session import SessionManager
from tests.unit.helpers import ruleset, salary, start, transfer


class FakeCompiler:
    """handle.get sleeps `delay` (per ruleset version); honour=False ignores the timeout (a buggy compiler)."""

    def __init__(self, delay: float = 0.0, honour: bool = True):
        self.delay, self.honour = delay, honour
        self.per_version: dict[str, float] = {}
        self.gets = 0

    def prefetch(self, rs: dict) -> None:
        return None

    def get_ruleset(self, rs: dict) -> "FakeHandle":
        return FakeHandle(self, rs)


class FakeHandle:
    def __init__(self, c: FakeCompiler, rs: dict):
        self.c, self.rs = c, rs

    async def get(self, timeout_s: float) -> dict:
        self.c.gets += 1
        d = self.c.per_version.get(str(self.rs.get("version")), self.c.delay)
        wait = min(d, max(0.0, timeout_s)) if self.c.honour else d
        if wait > 0:
            await asyncio.sleep(wait)
        return {"version": str(self.rs.get("version")), "default": self.rs["default"], "rules": [],
                "complete": wait >= d, "failed": []}


def _install(c, budget=7.0, grace=0.5, quiet=1.0, gmax=4.0) -> SessionManager:
    m = SessionManager(c, budget, 7200, gap_grace_s=grace, gap_quiet_s=quiet, gap_max_s=gmax)
    app.state.manager = m
    return m


@pytest.fixture
async def hc():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", timeout=30) as c:
        yield c


async def _post(hc, ev):
    t = time.perf_counter()
    r = await hc.post("/decide", json=ev)
    return r, time.perf_counter() - t


# ---- slow compile -------------------------------------------------------------------------------------------

async def test_slow_compile_honouring_timeout_answers_in_budget(hc):
    fc = FakeCompiler(delay=60.0, honour=True)
    m = _install(fc, budget=2.0)
    await hc.post("/decide", json=start("SC1"))
    r, dt = await _post(hc, transfer("SC1", 2, 1, 1000))
    assert r.status_code == 200 and r.json()["decision"] == "APPROVE"
    assert dt < 2.5, dt
    assert r.json()["balance_after"] == 99000
    assert m.sessions["SC1"].ledger.accounts["A-1"].available == 99000


async def test_compile_ignoring_timeout_is_dropped_without_effect(hc):
    fc = FakeCompiler(delay=2.5, honour=False)
    m = _install(fc, budget=1.0)
    await hc.post("/decide", json=start("SC2"))
    r, dt = await _post(hc, transfer("SC2", 2, 1, 1000))
    assert r.status_code == 503 and r.json() == {"error": "TIMEOUT"}
    assert dt < 1.0 + 0.5 + 0.2, dt                        # _wait answers at deadline + 0.5
    await asyncio.sleep(1.3)                                # let the stuck get() finish in the worker
    s = m.sessions["SC2"]
    assert s.ledger.accounts["A-1"].available == 100000     # no money effect after the budget
    assert 2 not in s.processed and len(s.history) == 1
    fc.delay = 0.0
    r, _ = await _post(hc, transfer("SC2", 3, 2, 500))
    assert r.status_code == 200 and r.json()["balance_after"] == 99500


# ---- deadline guard -------------------------------------------------------------------------------------------

async def test_deadline_guard_gap_plus_slow_compile_hold(hc):
    """Gap 0.8 s + a 0.5 s compile that ignores its timeout, budget 1.0: HOLD must leave no trace."""
    fc = FakeCompiler(delay=0.5, honour=False)
    m = _install(fc, budget=1.0, grace=0.0, quiet=0.0, gmax=0.0)
    await hc.post("/decide", json=start("DG1", rules=ruleset(default=("HOLD", "NONE")), gap_ms=800))
    r, dt = await _post(hc, transfer("DG1", 3, 1, 1000))   # seq 2 missing
    assert r.status_code == 503 and r.json() == {"error": "TIMEOUT"}, (r.status_code, r.text)
    s = m.sessions["DG1"]
    assert s.ledger.accounts["A-1"].available == 100000
    assert s.ledger.holds == {} and sum(s.ledger.holds_per_hour.values()) == 0
    assert 3 not in s.processed and len(s.history) == 1
    r, _ = await _post(hc, transfer("DG1", 2, 0.5, 1000))   # the late copy of the missing seq
    assert r.status_code == 409 and r.json() == {"error": "STALE_SEQ"}
    r, _ = await _post(hc, transfer("DG1", 3, 1, 1000))     # re-delivery of the dropped event
    assert r.status_code == 503                             # the stored 503 is replayed, not re-processed
    fc.delay = 0.0
    r, _ = await _post(hc, salary("DG1", 4, 2, 10))
    assert r.status_code == 200 and r.json()["balance_after"] == 100010


async def test_gap_longer_than_budget(hc):
    """gap_timeout_ms 3000 with budget 1 s: the waiting event is answered 503 in time and leaves no effect."""
    _install(FakeCompiler(), budget=1.0, grace=0.0, quiet=0.0, gmax=0.0)
    m = app.state.manager
    await hc.post("/decide", json=start("DG2", gap_ms=3000))
    r, dt = await _post(hc, transfer("DG2", 3, 1, 1000))
    assert r.status_code == 503 and dt < 1.7, (r.status_code, dt)
    await asyncio.sleep(1.6)                                # the worker gives up seq 2 and reaches seq 3
    s = m.sessions["DG2"]
    assert s.ledger.accounts["A-1"].available == 100000 and 3 not in s.processed


async def test_multiple_pending_gaps_do_not_stack(hc):
    _install(FakeCompiler(), budget=7.0)                    # production gap params: 1.5 + 0.5, quiet 1, cap 4
    await hc.post("/decide", json=start("MG1", gap_ms=1500))
    evs = [transfer("MG1", 3, 1, 100), transfer("MG1", 5, 2, 100), transfer("MG1", 6, 3, 100)]  # 2 and 4 missing
    res = await asyncio.gather(*[_post(hc, e) for e in evs])
    for r, dt in res:
        assert r.status_code == 200
    worst = max(dt for _, dt in res)
    print(f"multiple gaps: worst latency {worst:.2f}s")
    assert worst < 2.4, worst                               # one gap wait (2.0 s), not two
    assert [r.json()["balance_after"] for r, _ in res] == [99900, 99800, 99700]


async def test_gap_then_slow_compile_within_budget(hc):
    fc = FakeCompiler(delay=60.0, honour=True)
    m = _install(fc, budget=3.0)
    await hc.post("/decide", json=start("GS1", gap_ms=1500))
    r, dt = await _post(hc, transfer("GS1", 3, 1, 1000))
    print(f"gap+slow compile: {r.status_code} in {dt:.2f}s")
    assert r.status_code == 200 and dt < 3.0, (r.status_code, dt)   # 2.0 gap + compile until deadline - 0.3
    assert m.sessions["GS1"].ledger.accounts["A-1"].available == 99000


# ---- client cancellation --------------------------------------------------------------------------------------

async def _cancel_after(hc, ev, delay):
    t = asyncio.create_task(hc.post("/decide", json=ev))
    await asyncio.sleep(delay)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


async def test_cancel_while_waiting_for_gap(hc):
    m = _install(FakeCompiler(), budget=7.0)
    await hc.post("/decide", json=start("CX1"))
    await _cancel_after(hc, transfer("CX1", 3, 1, 300), 0.2)
    r, _ = await _post(hc, transfer("CX1", 2, 0.5, 200))
    assert r.status_code == 200 and r.json()["balance_after"] == 99800
    r, _ = await _post(hc, transfer("CX1", 3, 1, 300))      # the client retries the cancelled one
    assert r.status_code == 200 and r.json()["balance_after"] == 99500
    r, _ = await _post(hc, transfer("CX1", 4, 2, 500))
    assert r.json()["balance_after"] == 99000
    s = m.sessions["CX1"]
    assert not s.pending and [e["seq"] for e in s.history] == [1, 2, 3, 4]


async def test_cancel_while_waiting_for_rules(hc):
    fc = FakeCompiler(delay=0.6, honour=True)
    m = _install(fc, budget=7.0)
    await hc.post("/decide", json=start("CX2"))
    await _cancel_after(hc, transfer("CX2", 2, 1, 300), 0.2)
    r, _ = await _post(hc, transfer("CX2", 3, 2, 200))
    assert r.status_code == 200 and r.json()["balance_after"] == 99500
    s = m.sessions["CX2"]
    assert not s.pending and all(sl.future.done() for sl in s.slots.values())
    assert [e["seq"] for e in s.history] == [1, 2, 3]


async def test_cancel_duplicate_while_original_waits(hc):
    fc = FakeCompiler(delay=0.6, honour=True)
    m = _install(fc, budget=7.0)
    await hc.post("/decide", json=start("CX3"))
    ev = transfer("CX3", 2, 1, 300)
    orig = asyncio.create_task(_post(hc, ev))
    await asyncio.sleep(0.05)
    await _cancel_after(hc, ev, 0.1)
    r, _ = await orig
    assert r.status_code == 200 and r.json()["balance_after"] == 99700
    r2, _ = await _post(hc, ev)
    assert r2.json() == r.json()
    assert m.sessions["CX3"].ledger.accounts["A-1"].available == 99700


# ---- exceptions (D17) -----------------------------------------------------------------------------------------

async def test_debit_raises_once(hc, monkeypatch):
    m = _install(FakeCompiler(), budget=7.0)
    await hc.post("/decide", json=start("EX1"))
    orig = Ledger.debit
    calls = {"n": 0}

    def boom(self, a, amt):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("injected")
        return orig(self, a, amt)

    monkeypatch.setattr(Ledger, "debit", boom)
    r, _ = await _post(hc, transfer("EX1", 2, 1, 1000))
    body = r.json()
    print("debit raised ->", r.status_code, body)
    s = m.sessions["EX1"]
    # LED-01 fix: the error happens before any money moves, so the answer is DECLINE with no effect (consistent)
    assert r.status_code == 200 and body["decision"] == "DECLINE"
    assert body["balance_after"] == 100000 and s.ledger.accounts["A-1"].available == 100000
    assert 2 in s.processed                                 # recorded in history (velocity facts count it)
    r, _ = await _post(hc, transfer("EX1", 3, 2, 500))
    assert r.json()["balance_after"] == 99500               # the next event works; 1000 never debited


async def test_reserve_raises_once_default_hold(hc, monkeypatch):
    m = _install(FakeCompiler(), budget=7.0)
    await hc.post("/decide", json=start("EX2", rules=ruleset(default=("HOLD", "NONE"))))
    monkeypatch.setattr(Ledger, "reserve", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("injected")))
    r, _ = await _post(hc, transfer("EX2", 2, 1, 1000))
    body = r.json()
    print("reserve raised ->", r.status_code, body)
    s = m.sessions["EX2"]
    assert r.status_code == 200
    assert s.ledger.holds == {} and s.ledger.accounts["A-1"].available == 100000
    # LED-01 fix: no money moved, so the answer is DECLINE (consistent with the untouched ledger)
    assert body["decision"] == "DECLINE"


async def test_internal_credit_raises_partial_state(hc, monkeypatch):
    m = _install(FakeCompiler(), budget=7.0)
    await hc.post("/decide", json=start("EX3"))
    monkeypatch.setattr(Ledger, "credit", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("injected")))
    r, _ = await _post(hc, transfer("EX3", 2, 1, 1000, rail="INTERNAL", payee="A-2"))
    s = m.sessions["EX3"]
    print("credit raised ->", r.status_code, r.json(), {k: v.available for k, v in s.ledger.accounts.items()})
    assert r.status_code == 200
    # sender debited, receiver not credited: a partial money effect is kept
    assert s.ledger.accounts["A-1"].available == 99000 and s.ledger.accounts["A-2"].available == 50000


# ---- latency isolation ----------------------------------------------------------------------------------------

async def test_latency_isolation_between_sessions(hc):
    fc = FakeCompiler()
    fc.per_version["SLOW"] = 60.0
    _install(fc, budget=3.0)
    slow_rules = {"version": "SLOW", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}
    await hc.post("/decide", json=start("ISO-A", rules=slow_rules))
    await hc.post("/decide", json=start("ISO-B"))
    stuck = asyncio.create_task(_post(hc, transfer("ISO-A", 2, 1, 100)))
    stuck_gap = asyncio.create_task(_post(hc, transfer("ISO-A", 5, 1, 100)))
    await asyncio.sleep(0.05)
    t = time.perf_counter()
    res = await asyncio.gather(*[_post(hc, transfer("ISO-B", 2 + i, 1 + i * 0.01, 10)) for i in range(30)])
    burst = time.perf_counter() - t
    lat = sorted(dt for _, dt in res)
    print(f"isolation: burst 30 in {burst*1000:.0f} ms, p50 {lat[15]*1000:.0f} ms, max {lat[-1]*1000:.0f} ms")
    assert all(r.status_code == 200 for r, _ in res)
    assert burst < 1.0
    r, dt = await stuck
    await stuck_gap
    print(f"isolation: stuck session answered {r.status_code} in {dt:.2f}s")


# ---- memory and eviction --------------------------------------------------------------------------------------

async def test_memory_2000_sessions_and_eviction(hc):
    m = _install(FakeCompiler(), budget=7.0)
    tracemalloc.start()
    base = tracemalloc.take_snapshot()
    for i in range(2000):
        sid = f"MEM-{i}"
        await hc.post("/decide", json=start(sid))
        await hc.post("/decide", json=transfer(sid, 2, 1, 100))
        await hc.post("/decide", json=salary(sid, 3, 2, 50))
    snap = tracemalloc.take_snapshot()
    grown = sum(s.size_diff for s in snap.compare_to(base, "filename"))
    tracemalloc.stop()
    print(f"memory: 2000 sessions x 3 events -> +{grown/1e6:.1f} MB ({grown/2000/1024:.1f} KiB/session)")
    assert len(m.sessions) == 2000
    # A recently finished night is not evicted, so its duplicates still replay.
    assert m.evict_idle() == 0
    r = await hc.post("/decide", json=transfer("MEM-7", 2, 1, 100))
    assert r.status_code == 200 and r.json()["balance_after"] == 99900
    # After the TTL, an evicted night's duplicate is no longer recognised.
    m.ttl_s = 0.0
    assert m.evict_idle() == 2000
    r = await hc.post("/decide", json=transfer("MEM-7", 2, 1, 100))
    print("duplicate after eviction ->", r.status_code, r.text)
