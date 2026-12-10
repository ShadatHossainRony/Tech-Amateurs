"""Accuracy eval of the rule compiler on tests/compiler_eval/corpus.jsonl (calls the real LLM).

    python -m tests.compiler_eval.run_eval [--model X] [--limit N] [--concurrency 6] [--ids c01 c07]

Every compile is fresh: fixtures and the JSONL cache are bypassed. Exact match compares canonical JSON with
types kept; only the free-text note of an UNDEFINED fact is ignored.
"""

from __future__ import annotations

import argparse
import asyncio
import difflib
import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

from app.config import settings
from app.rules import schema
from app.rules.compiler import CompileError, RuleCompiler

CORPUS = Path(__file__).with_name("corpus.jsonl")


def load_corpus() -> list[dict]:
    return [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines() if line.strip()]


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, round(p / 100 * (len(xs) - 1))))] if xs else float("nan")


def diff(expected: dict, got: dict) -> str:
    a = json.dumps(expected, indent=1, sort_keys=True, ensure_ascii=False).splitlines()
    b = json.dumps(got, indent=1, sort_keys=True, ensure_ascii=False).splitlines()
    return "\n".join(difflib.unified_diff(a, b, "expected", "got", lineterm="", n=1))


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--concurrency", type=int, default=6)
    ap.add_argument("--ids", nargs="*")
    args = ap.parse_args()
    model = args.model or settings.model
    if not model:
        print("No model: pass --model or set NW_MODEL", file=sys.stderr)
        return 2
    cases = load_corpus()
    if args.ids:
        cases = [c for c in cases if c["id"] in set(args.ids)]
    if args.limit:
        cases = cases[: args.limit]

    comp = RuleCompiler(settings, model=model, use_stores=False)
    sem = asyncio.Semaphore(max(1, args.concurrency))
    results: list[dict] = []

    async def one(case: dict) -> None:
        async with sem:
            t0 = time.monotonic()
            try:
                res = await comp.compile_detailed(case["text"])
                got, err, attempts, problems, notes = res.compiled, None, res.attempts, res.problems, res.notes
            except CompileError as e:
                got, err, attempts, problems, notes = None, str(e), 0, [], []
            ms = (time.monotonic() - t0) * 1000
            ok = got is not None and schema.same_rule(got, case["expected"])
            results.append({**case, "got": got, "error": err, "ok": ok, "ms": ms, "attempts": attempts,
                            "problems": problems, "notes": notes})

    t0 = time.monotonic()
    await asyncio.gather(*(one(c) for c in cases))
    wall = time.monotonic() - t0
    results.sort(key=lambda r: r["id"])

    by_cat: dict[str, list[bool]] = defaultdict(list)
    for r in results:
        by_cat[r["category"]].append(r["ok"])
    n_ok = sum(r["ok"] for r in results)
    lat = [r["ms"] for r in results]
    print(f"\nModel {model} | effort {settings.reasoning_effort if comp._is_reasoning() else '-'} | "
          f"{len(results)} cases | wall {wall:.1f}s | concurrency {args.concurrency}")
    print(f"EXACT MATCH: {n_ok}/{len(results)} = {100 * n_ok / max(1, len(results)):.1f}%")
    print(f"latency p50 {pct(lat, 50):.0f} ms | p95 {pct(lat, 95):.0f} ms | max {max(lat):.0f} ms | "
          f"mean {statistics.mean(lat):.0f} ms")
    print(f"retries used: {sum(max(0, r['attempts'] - 1) for r in results)} | outcome overrides: "
          f"{sum(bool(r['notes']) for r in results)} | guard problems kept: {sum(bool(r['problems']) for r in results)}"
          f" | hard failures: {sum(r['error'] is not None for r in results)}")
    print("\n| category | exact |\n|---|---|")
    for cat in sorted(by_cat):
        v = by_cat[cat]
        print(f"| {cat} | {sum(v)}/{len(v)} |")
    for r in results:
        if r["ok"]:
            continue
        print(f"\n--- MISMATCH {r['id']} [{r['category']}] {r['ms']:.0f} ms attempts={r['attempts']}")
        print(f"text: {r['text']}")
        if r["error"]:
            print(f"error: {r['error']}")
        else:
            print(diff(r["expected"], r["got"]))
        if r["problems"]:
            print(f"guard problems: {r['problems']}")
        if r["notes"]:
            print(f"overrides: {r['notes']}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
