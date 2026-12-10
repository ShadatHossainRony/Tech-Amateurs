"""Hard compiler cases written by hand (tests/live/hard_corpus.jsonl): near-twin keywords, undefined
windows, negated groups, typed values, enums in plain words, Bangla and injection-looking quotes.

  python -m tests.live.hard_eval --models gpt-5.4-mini gpt-5.5

Fresh compiles (fixtures and cache bypassed). The free-text note after "UNDEFINED:" is ignored.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

from app.config import settings
from app.rules.compiler import RuleCompiler

CORPUS = Path(__file__).with_name("hard_corpus.jsonl")


def norm(node: Any) -> Any:
    if isinstance(node, dict):
        out = {k: norm(v) for k, v in node.items()}
        if isinstance(out.get("fact"), str) and out["fact"].startswith("UNDEFINED:"):
            out["fact"] = "UNDEFINED:"
        return out
    if isinstance(node, list):
        return [norm(x) for x in node]
    return node


def canon(x: Any) -> str:
    return json.dumps(norm(x), sort_keys=True, ensure_ascii=False)


async def run(model: str, cases: list[dict]) -> tuple[int, list[str], list[float]]:
    compiler = RuleCompiler(settings, model=model, use_stores=False)
    sem = asyncio.Semaphore(6)
    misses: list[str] = []
    times: list[float] = []

    async def one(case: dict) -> None:
        async with sem:
            t0 = time.perf_counter()
            try:
                got = await compiler.compile_text(case["text"])
            except Exception as exc:                         # noqa: BLE001
                got = {"error": str(exc)}
            times.append(time.perf_counter() - t0)
            if canon(got) != canon(case["expected"]):
                misses.append(f"{case['id']} [{case['category']}]\n    expected {canon(case['expected'])}\n"
                              f"    got      {canon(got)}")

    await asyncio.gather(*(one(c) for c in cases))
    return len(cases) - len(misses), sorted(misses), times


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="+", default=[settings.model])
    args = parser.parse_args()
    cases = [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines() if line.strip()]
    results = await asyncio.gather(*(run(m, cases) for m in args.models))
    worst = 0
    for model, (ok, misses, times) in zip(args.models, results):
        times.sort()
        print(f"== {model}: {ok}/{len(cases)} exact | p50 {times[len(times) // 2]:.2f}s | max {times[-1]:.2f}s")
        for m in misses:
            print("  MISS", m)
        worst = max(worst, len(misses))
    return 1 if worst else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
