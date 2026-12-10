"""Load and concurrency test against a running service (PLAN step 14).

Runs N nights at the same time. Each night sends a burst of transfers on one account, all at
once and in shuffled order, plus duplicates and an out-of-order pair. Checks:
  * every response is 200, and duplicates get identical answers;
  * no overspend: exactly balance // amount transfers are approved, the lowest seqs first;
  * latency stays well under the grader's 8 s limit.

Usage:
  python -m scripts.load_test --base-url https://your-domain --nights 10 --burst 30
"""

from __future__ import annotations

import argparse
import asyncio
import random
import statistics
import sys
import time
import uuid

import httpx

from datetime import datetime, timedelta, timezone

BASE = datetime(2026, 12, 10, 22, 30, tzinfo=timezone(timedelta(hours=6)))


def _ts(minute: int) -> str:
    return (BASE + timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%S+06:00")


def _start(sid: str, balance: int) -> dict:
    return {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": _ts(0), "received_at": _ts(0),
            "config": {"night_start": _ts(0), "night_end": _ts(300), "hold_capacity_per_hour": 5,
                       "gap_timeout_ms": 1500,
                       "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": balance}],
                       "rules": {"version": "LOAD", "default": {"decision": "APPROVE", "reason": "NONE"},
                                 "rules": []}}}


def _transfer(sid: str, seq: int, amount: int) -> dict:
    return {"session_id": sid, "seq": seq, "type": "TRANSFER", "ts": _ts(seq), "received_at": _ts(seq),
            "customer": {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 900,
                         "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Dhaka"},
            "account_id": "A-1", "amount": amount, "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
            "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None}}


SERVER_MS: list[float] = []


async def _post(client: httpx.AsyncClient, ev: dict, latencies: list[float]) -> tuple[int, dict]:
    t0 = time.perf_counter()
    resp = await client.post("/decide", json=ev)
    latencies.append(time.perf_counter() - t0)
    timing = resp.headers.get("server-timing", "")
    if "dur=" in timing:
        SERVER_MS.append(float(timing.split("dur=")[1].split(";")[0]))
    try:
        return resp.status_code, resp.json()
    except ValueError:                              # e.g. a proxy error page: report it, don't crash
        return resp.status_code, {"_raw": resp.text[:120], "_server": resp.headers.get("server")}


async def run_night(client: httpx.AsyncClient, burst: int, latencies: list[float]) -> list[str]:
    sid = f"LOAD-{uuid.uuid4().hex[:10]}"
    balance, amount = 10_000, 1_000
    problems: list[str] = []
    status, _ = await _post(client, _start(sid, balance), latencies)
    if status != 200:
        return [f"{sid}: SESSION_START -> {status}"]

    events = [_transfer(sid, seq, amount) for seq in range(2, 2 + burst)]
    sends = events + random.sample(events, k=min(5, len(events)))          # some duplicates
    random.shuffle(sends)
    results = await asyncio.gather(*(_post(client, e, latencies) for e in sends))

    seen: dict[int, dict] = {}
    for ev, (status, body) in zip(sends, results):
        if status != 200:
            problems.append(f"{sid} seq {ev['seq']}: status {status} {body}")
            continue
        if ev["seq"] in seen and seen[ev["seq"]] != body:
            problems.append(f"{sid} seq {ev['seq']}: duplicate answered differently")
        seen[ev["seq"]] = body
    approved = sorted(s for s, b in seen.items() if b.get("decision") == "APPROVE")
    expected = list(range(2, 2 + min(burst, balance // amount)))
    if approved != expected:
        problems.append(f"{sid}: approved seqs {approved} != expected {expected} (overspend or misorder)")
    return problems


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--nights", type=int, default=10)
    parser.add_argument("--burst", type=int, default=30)
    parser.add_argument("--http2", action="store_true", help="multiplex all requests over HTTP/2 (needs the h2 package)")
    parser.add_argument("--warm", action="store_true",
                        help="open every connection before the bursts (like a grader with a warm connection pool)")
    args = parser.parse_args()

    latencies: list[float] = []
    # One connection per in-flight request: a client-side queue would delay events by seconds,
    # which breaks the grader's guarantee that a wave arrives within ~100 ms.
    conns = args.nights * (args.burst + 6) + 10
    async with httpx.AsyncClient(base_url=args.base_url, timeout=15.0, http2=args.http2,
                                 limits=httpx.Limits(max_connections=conns, max_keepalive_connections=conns)) as client:
        health = await client.get("/health")
        print(f"health: {health.status_code} {health.text}")
        if args.warm:                               # TLS handshakes happen now, not during the bursts
            await asyncio.gather(*(client.get("/health") for _ in range(conns)))
        t0 = time.perf_counter()
        results = await asyncio.gather(*(run_night(client, args.burst, latencies) for _ in range(args.nights)))
        elapsed = time.perf_counter() - t0

    problems = [p for night in results for p in night]
    lat = sorted(latencies)
    p95 = lat[int(0.95 * (len(lat) - 1))] if lat else 0.0
    print(f"requests: {len(lat)} in {elapsed:.2f}s | latency p50 {statistics.median(lat) * 1000:.0f} ms, "
          f"p95 {p95 * 1000:.0f} ms, max {lat[-1] * 1000:.0f} ms")
    if SERVER_MS:
        srv = sorted(SERVER_MS)
        print(f"server-side time (Server-Timing): p50 {statistics.median(srv):.0f} ms, "
              f"p95 {srv[int(0.95 * (len(srv) - 1))]:.0f} ms, max {srv[-1]:.0f} ms")
    print("problems:" if problems else "problems: none")
    for p in problems:
        print("  -", p)
    return 1 if problems or (lat and lat[-1] > 7.0) else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
