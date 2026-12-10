"""Replay a night file the way the grader does and diff every graded field (PLAN step 10).

Night file format = the organizers' Night 0 format:
  {"waves": [{"kind": "ooo", "order": [4, 3]}, ...],
   "deliveries": [{"event": {...} | "raw": "<body>", "wave": "seq"|"ooo", "block": 0,
                   "status": 200, "body": {...}}, ..., {"sleep": 2.0}, ...]}
"seq" deliveries are sent one at a time; consecutive "ooo" deliveries of one block are sent
concurrently in the wave's order with a small stagger.

Usage:
  python -m tests.replay.replay --base-url http://localhost:8000 --night tests/fixtures/night_0.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

GRADED_FIELDS = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")


def _canon(v: Any) -> str:
    return json.dumps(v, sort_keys=True, ensure_ascii=False)


@dataclass
class Result:
    seq: Any
    type: str
    checks: int
    diffs: list[str]
    status: int
    body: Any
    ms: float = 0.0


@dataclass
class Report:
    results: list[Result] = field(default_factory=list)

    @property
    def checks(self) -> int:
        return sum(r.checks for r in self.results)

    @property
    def failed(self) -> int:
        return sum(len(r.diffs) for r in self.results)

    def render(self, verbose: bool = False) -> str:
        lines = []
        for r in self.results:
            mark = "OK " if not r.diffs else "BAD"
            if r.diffs or verbose:
                lines.append(f"[{mark}] seq={r.seq} {r.type} -> {r.status} ({r.ms:.0f} ms) {r.body}")
                lines += [f"       - {d}" for d in r.diffs]
        passed = self.checks - self.failed
        pct = 100.0 * passed / self.checks if self.checks else 100.0
        lines.append(f"checks passed: {passed}/{self.checks} ({pct:.1f}%)")
        return "\n".join(lines)


def compare(exp_status: int, exp_body: dict, status: int, body: Any) -> tuple[int, list[str]]:
    diffs: list[str] = []
    checks = 1
    if status != exp_status:
        diffs.append(f"status {status} != expected {exp_status}")
    if not isinstance(body, dict):
        return checks, diffs + ["body is not a JSON object"]
    if exp_status != 200:
        checks += 1
        if body.get("error") != exp_body.get("error"):
            diffs.append(f"error {body.get('error')!r} != expected {exp_body.get('error')!r}")
        return checks, diffs
    for name in GRADED_FIELDS:
        if name in exp_body:
            checks += 1
            if _canon(body.get(name)) != _canon(exp_body[name]):
                diffs.append(f"{name}: {body.get(name)!r} != expected {exp_body[name]!r}")
    got_facts = body.get("facts") or {}
    if "facts" in exp_body:                     # strict: no extra facts (event.*, disabled rules, unread)
        for name in got_facts:
            if name not in exp_body["facts"]:
                diffs.append(f"facts[{name}] is not expected (extra key)")
    for name, value in (exp_body.get("facts") or {}).items():
        checks += 1
        if name not in got_facts:
            diffs.append(f"facts[{name}] missing (expected {value!r})")
        elif _canon(got_facts[name]) != _canon(value):
            diffs.append(f"facts[{name}]: {got_facts[name]!r} != expected {value!r}")
    return checks, diffs


async def _post(client: httpx.AsyncClient, delivery: dict, session_map: dict[str, str]) -> tuple[int, Any, float]:
    if "raw" in delivery:
        content = delivery["raw"].encode("utf-8")
    else:
        ev = dict(delivery["event"])
        if isinstance(ev.get("session_id"), str):
            ev["session_id"] = session_map.setdefault(ev["session_id"], ev["session_id"])
        content = json.dumps(ev, ensure_ascii=False).encode("utf-8")
    t0 = time.perf_counter()
    resp = await client.post("/decide", content=content, headers={"content-type": "application/json"})
    ms = (time.perf_counter() - t0) * 1000
    try:
        return resp.status_code, resp.json(), ms
    except ValueError:
        return resp.status_code, resp.text, ms


def _order_group(group: list[dict], order: list[int] | None) -> list[dict]:
    if not order:
        return group
    remaining, ordered = list(group), []
    for seq in order:
        for i, d in enumerate(remaining):
            if (d.get("event") or {}).get("seq") == seq:
                ordered.append(remaining.pop(i))
                break
    return ordered + remaining


async def replay(night: dict, client: httpx.AsyncClient, fresh_sessions: bool = True,
                 stagger_s: float = 0.05) -> Report:
    deliveries, waves = night["deliveries"], night.get("waves", [])
    session_map: dict[str, str] = {}
    if fresh_sessions:
        suffix = "-" + uuid.uuid4().hex[:8]
        for d in deliveries:
            sid = (d.get("event") or {}).get("session_id")
            if isinstance(sid, str):
                session_map.setdefault(sid, sid + suffix)

    report = Report()

    def record(d: dict, status: int, body: Any, ms: float = 0.0) -> None:
        ev = d.get("event") or {}
        checks, diffs = compare(d.get("status", 200), d.get("body") or {}, status, body)
        report.results.append(Result(ev.get("seq"), ev.get("type", "raw"), checks, diffs, status, body, ms))

    i = 0
    while i < len(deliveries):
        d = deliveries[i]
        if "sleep" in d and "event" not in d and "raw" not in d:   # {"sleep": seconds}: simulate a pause
            await asyncio.sleep(float(d["sleep"]))
            i += 1
            continue
        if d.get("wave") == "ooo":
            block = d.get("block", 0)
            group = []
            while i < len(deliveries) and deliveries[i].get("wave") == "ooo" and deliveries[i].get("block", 0) == block:
                group.append(deliveries[i])
                i += 1
            order = waves[block].get("order") if block < len(waves) else None
            ordered = _order_group(group, order)

            async def send(k: int, item: dict) -> tuple[dict, int, Any, float]:
                await asyncio.sleep(k * stagger_s)
                status, body, ms = await _post(client, item, session_map)
                return item, status, body, ms

            for item, status, body, ms in await asyncio.gather(*(send(k, g) for k, g in enumerate(ordered))):
                record(item, status, body, ms)
        else:
            status, body, ms = await _post(client, d, session_map)
            record(d, status, body, ms)
            i += 1
    return report


async def _main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--night", action="append", required=True)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    total_failed = 0
    async with httpx.AsyncClient(base_url=args.base_url, timeout=10.0) as client:
        for path in args.night:
            night = json.loads(Path(path).read_text(encoding="utf-8"))
            report = await replay(night, client)
            print(f"== {path}")
            print(report.render(verbose=args.verbose))
            total_failed += report.failed
    return 1 if total_failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
