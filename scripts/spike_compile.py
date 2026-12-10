"""Model spike: exact match and latency of candidate models on the 3 Night 0 rule texts.

    python scripts/spike_compile.py                       # list models, run the default candidates
    python scripts/spike_compile.py --models gpt-4.1-mini o4-mini --runs 5
    python scripts/spike_compile.py --list                # only list the models the key can use

Each run is a fresh compile through the real compiler path (schema + guards + one guard retry), with the
fixtures and the JSONL cache bypassed. The team picks the model from the printed table.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402
from app.rules import schema  # noqa: E402
from app.rules.compiler import CompileError, RuleCompiler  # noqa: E402

FIXTURES = json.loads((ROOT / "tests" / "fixtures" / "compiled_rules.json").read_text(encoding="utf-8"))["rules"]

# Preference order; the first available fast chat models and reasoning models are tried.
CHAT_PREFS = ["gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini", "gpt-4o", "gpt-4.1-nano"]
REASONING_PREFS = ["gpt-5-mini", "o4-mini", "gpt-5", "gpt-5-nano", "o3-mini", "o3"]


def pct(xs: list[float], p: float) -> float:
    if not xs:
        return float("nan")
    xs = sorted(xs)
    k = min(len(xs) - 1, max(0, round(p / 100 * (len(xs) - 1))))
    return xs[k]


async def list_models() -> list[str]:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=settings.openai_api_key, max_retries=1, timeout=20)
    ids = []
    async for m in client.models.list():
        ids.append(m.id)
    return sorted(ids)


async def run_model(model: str, runs: int, effort: str | None) -> dict:
    comp = RuleCompiler(settings, model=model, use_stores=False)
    if effort:
        comp.settings = type(settings)(**{**settings.__dict__, "reasoning_effort": effort})
    lat: list[float] = []
    exact = total = fails = retries = guard_left = overrides = 0
    mismatches: list[str] = []
    for r in range(runs):
        for i, fx in enumerate(FIXTURES):
            comp._mem.clear()
            comp._failed_at.clear()
            total += 1
            t0 = time.monotonic()
            try:
                res = await comp.compile_detailed(fx["text"])
            except CompileError as e:
                fails += 1
                lat.append((time.monotonic() - t0) * 1000)
                mismatches.append(f"run{r} text{i}: FAILED {e}")
                continue
            lat.append((time.monotonic() - t0) * 1000)
            retries += res.attempts - 1
            guard_left += bool(res.problems)
            overrides += bool(res.notes)
            if schema.same_rule(res.compiled, fx["compiled"]):
                exact += 1
            else:
                mismatches.append(f"run{r} text{i}: {schema.canonical(res.compiled)}")
    return {"model": model, "effort": comp.settings.reasoning_effort if comp._is_reasoning() else "-", "kind":
            "reasoning" if comp._is_reasoning() else "chat", "exact": exact, "total": total, "fails": fails,
            "retries": retries, "guard_left": guard_left, "overrides": overrides,
            "p50": pct(lat, 50), "p95": pct(lat, 95), "max": max(lat) if lat else float("nan"),
            "dropped": sorted(comp._dropped_params), "json_mode": comp._json_mode, "mismatches": mismatches}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="*")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--effort", default=None, help="reasoning effort override for reasoning models")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()
    if not settings.openai_api_key:
        sys.exit("OPENAI_API_KEY is not set (put it in .env)")

    available = await list_models()
    print(f"{len(available)} models available to this key:")
    print(", ".join(available))
    if args.list:
        return
    models = args.models or (
        [m for m in CHAT_PREFS if m in available][:2] + [m for m in REASONING_PREFS if m in available][:2])
    print(f"\nCandidates: {models}  runs={args.runs}  texts={len(FIXTURES)}  timeout={settings.compile_timeout_s}s\n")

    results = []
    for m in models:
        print(f"... {m}", flush=True)
        results.append(await run_model(m, args.runs, args.effort))

    print("\n| model | kind | effort | exact | failed | retries | guard problems kept | outcome overrides "
          "| p50 ms | p95 ms | max ms | notes |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in results:
        notes = []
        if r["dropped"]:
            notes.append("dropped " + ",".join(r["dropped"]))
        if r["json_mode"]:
            notes.append("JSON mode fallback")
        print(f"| {r['model']} | {r['kind']} | {r['effort']} | {r['exact']}/{r['total']} | {r['fails']} | "
              f"{r['retries']} | {r['guard_left']} | {r['overrides']} | {r['p50']:.0f} | {r['p95']:.0f} | "
              f"{r['max']:.0f} | {'; '.join(notes)} |")
    for r in results:
        if r["mismatches"]:
            print(f"\n{r['model']} mismatches:")
            for line in r["mismatches"][:6]:
                print("  ", line)


if __name__ == "__main__":
    asyncio.run(main())
