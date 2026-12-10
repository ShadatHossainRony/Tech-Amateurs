# Rule compiler: notes, results and open questions

Owner: rule-compiler branch (`feat/rule-compiler`). Interface: `docs/BRIEF_RULE_COMPILER.md` §3, unchanged.

## What is here

| File | What it does |
|---|---|
| `app/rules/keywords.py` | The 93 keywords with meanings copied from RL §2, decisions, reasons, operators, `UNDEFINED_PREFIX`; plus `ENUMS` (published enum values, not part of the contract) |
| `app/rules/schema.py` | Strict Structured Outputs schema (recursive `$defs`, fact enum = 93 keywords + `UNDEFINED`, separate `undefined_note`), conversion to the compiled format, type-strict validator, canonical JSON form |
| `app/rules/guards.py` | Outcome regex (wins when unambiguous), number check, quoted-string check, structure check |
| `app/rules/prompt.py` | `SYSTEM_PROMPT` (one constant, about 30 KB): task, format, operators, desk conventions, near-twins, UNDEFINED rule, security note, full keyword table, 9 few-shots (3 official Night 0 + 6 synthetic) |
| `app/rules/compiler.py` | `RuleCompiler`, `RulesetHandle`, `CompileError` |
| `scripts/spike_compile.py` | Model comparison on the 3 Night 0 texts |
| `tests/compiler_eval/` | 57-case corpus + `run_eval.py` |

### How a compile works
1. Lookup: memory, then fixtures (`NW_RULE_FIXTURES`), then the JSONL cache (`NW_CACHE_PATH`), then the LLM (only in `llm` mode). The key is the exact text.
2. Concurrent calls for one text share one `asyncio.Task`.
3. LLM: `client.chat.completions.create(model, messages=[system, user=text], response_format={"type": "json_schema", "json_schema": {"name": "compiled_rule", "strict": true, "schema": …}}, timeout=NW_COMPILE_TIMEOUT_S)`. Non-reasoning models get `temperature` + `seed`. Reasoning models get `reasoning_effort` instead. The client is `AsyncOpenAI(max_retries=1, timeout=…)`. The API was checked against the installed `openai==3.66.0` (signatures and types inspected).
4. Parse, validate, then guards. When a guard fails, one retry with the complaint appended to the user message; the candidate with the fewest guard problems is kept. A refusal, empty output, truncated output or invalid JSON counts as a failed attempt.
5. If a 400 error names `temperature` / `seed` / `reasoning_effort`, that parameter is dropped for the model and the call is repeated. If it names `response_format`/`schema`, the compiler falls back to JSON mode plus our validator. The spike shows whether either happened.
6. Success is cached in memory. It is appended to the JSONL file **only if it passed every guard** (see open question 2).
7. A failed text is not retried for `NW_COMPILE_FAIL_BACKOFF_S` seconds, so a broken rule cannot cause an LLM call on every money event.

### Extra environment knobs (read in `compiler.py`)
| Variable | Default | Meaning |
|---|---|---|
| `NW_COMPILE_ATTEMPTS` | 2 | LLM attempts per text, guard retry included |
| `NW_COMPILE_FAIL_BACKOFF_S` | 20 | Seconds before a failed text is tried again |
| `NW_SEED` | 7 | Seed for non-reasoning models |
| `NW_MODEL_KIND` | auto | `reasoning` / `chat` / `auto`. Auto treats names starting `o<digit>`, `gpt-5`, `gpt-6` or `gpt-oss` as reasoning models |

## Model spike (deliverable 3)

`python scripts/spike_compile.py [--models A B C] [--runs 5]`: 5 runs × 3 Night 0 texts per model through the full compile path (fixtures and cache bypassed).

Run 19:33 BST. The key can use 100 models. Candidates: 2 fast non-reasoning models and 4 reasoning models at
`reasoning_effort=low`. Timeout 6 s. Each model ran in its own process, all at the same time.

| model | kind | effort | exact | failed | retries | guard problems kept | outcome overrides | p50 ms | p95 ms | max ms |
|---|---|---|---|---|---|---|---|---|---|---|
| gpt-4.1-mini | chat | - | 15/15 | 0 | 0 | 0 | 0 | 2187 | 2312 | 2328 |
| gpt-4.1 | chat | - | 15/15 | 0 | 0 | 0 | 0 | 1234 | 1485 | 1485 |
| gpt-5-mini | reasoning | low | 15/15 | 0 | 0 | 0 | 0 | 2500 | 3516 | 3531 |
| gpt-5.4-mini | reasoning | low | 15/15 | 0 | 0 | 0 | 0 | 1625 | 2109 | 2125 |
| gpt-5.5 | reasoning | low | 15/15 | 0 | 0 | 0 | 0 | 2140 | 3890 | 4515 |
| gpt-6.2-sol | reasoning | low | 15/15 | 0 | 0 | 0 | 0 | 2578 | 3344 | 5313 |

No model rejected a parameter, and strict Structured Outputs worked for all of them (no JSON-mode fallback).
**Caveat:** the 3 Night 0 texts are also few-shot examples in the system prompt, so this spike only shows that
the models can reproduce them. It cannot tell the models apart. The corpus eval below is the deciding data.

**Team decision (19:37 BST): `gpt-5.4-mini`, `reasoning_effort=low`.** Set `NW_MODEL=gpt-5.4-mini`. The name
is recognized as a reasoning model automatically, so it gets `reasoning_effort` and no `temperature`/`seed`
(unit-tested). `NW_MODEL_KIND` is not needed.

## Accuracy report (deliverable 5)

### Final: gpt-5.4-mini, low effort (after the prompt fix below)

| run | exact | p50 ms | p95 ms | max ms | retries | overrides | guard problems kept |
|---|---|---|---|---|---|---|---|
| 1 | 57/57 | 1406 | 2516 | 2781 | 0 | 0 | 0 |
| 2 | 57/57 | 1453 | 2766 | 2907 | 0 | 0 | 0 |
| 3 | 57/57 | 1484 | 2297 | 3125 | 0 | 0 | 0 |

**171/171 (100 %)** over 3 full runs, plus 10/10 targeted runs of the senders near-twin cases. Every category is
at 100 %.

Before the fix, 8 full runs gave 455/456. The single miss was **c32**: the model marked `f.cp_senders_30m`
(30 minutes, current event counts) as UNDEFINED in 1 of 8 runs. The cause was the irregular names of the four
"distinct senders to this payee account" keywords. Fix (`prompt.py`): the near-twin section now lists them as a
window × current-event grid (15/30/60 counts, 60 does-not-count) and says all four are defined. This explains
the keyword family in general; it does not hard-code the test case.

Known gaps:
* The model is not perfectly deterministic: c32 flipped in 1 of 8 runs before the fix. The JSONL cache makes
  each text's first compile permanent. Pre-warming the cache with every rule text we see in practice nights
  removes that risk for those texts.
* The corpus has 57 cases written by one author, and the expected outputs still need a human review.

### Model comparison (run before the choice)

`python -m tests.compiler_eval.run_eval --model <model>`

Run 19:35 BST on all six spike candidates, so the team can choose with real data. 57 cases, concurrency 6,
fresh compiles (no fixtures, no cache), each model in its own process at the same time.

| model | kind | exact | p50 ms | p95 ms | max ms | retries | guard problems kept | mismatches |
|---|---|---|---|---|---|---|---|---|
| gpt-4.1-mini | chat | 55/57 (96.5 %) | 1734 | 3593 | 4703 | 2 | 1 | c19, c32 |
| gpt-4.1 | chat | 56/57 (98.2 %) | 1046 | 3343 | 3609 | 0 | 0 | c39 |
| gpt-5-mini | reasoning, low | 57/57 (100 %) | 2094 | 4109 | 4703 | 0 | 0 | none |
| gpt-5.4-mini | reasoning, low | 57/57 (100 %) | 1562 | 3156 | 3562 | 0 | 0 | none |
| gpt-5.5 | reasoning, low | 57/57 (100 %) | 2250 | 4125 | 4844 | 0 | 0 | none |
| gpt-6.2-sol | reasoning, low | 57/57 (100 %) | 2328 | 4344 | 5469 | 0 | 0 | none |

Failures:
* **gpt-4.1-mini c19** ("the date this customer first paid this payee is equal to null"): produced
  `counterparty.first_seen_days is_missing` instead of `event.counterparty.first_seen eq null`. Wrong keyword and
  wrong operator. No guard can catch this.
* **gpt-4.1-mini c32** (distinct senders to the payee, 30 minutes, current counts): produced
  `f.senders_to_cp_60m` instead of `f.cp_senders_30m`. The number guard caught it ("30 not used"), but the retry
  still got it wrong, so the best candidate was kept with a guard problem. This is a near-twin error.
* **gpt-4.1 c39** ("the payee's country is \"IN\""): produced `event.merchant.country` instead of UNDEFINED.
  That is the "closest keyword" mistake the prompt forbids. No guard can catch it.

Caveat: 57 cases is a small sample, and four models are tied at 100 %. A tie at 100 % says the corpus does not
separate them, not that they are perfect.

**The corpus's expected outputs need human review.** I wrote them by following SPEC §9 to the letter, and a unit
test checks that each is valid and passes every guard unchanged. That proves they are consistent, not that they
are right. Categories: night0 (3), operators (12), near_twin (17), enums (5), typed (4), grouping (4),
undefined (3), bangla (2), not (2), outcome (2), empty (2), security (1). Exact match keeps JSON types
(`true` ≠ `1`). Only the free-text note after `UNDEFINED:` is ignored.

## Open questions (safest reading taken)

1. **Depth limit.** ARCHITECTURE §11.3 says ≤ 5, BRIEF §4.3 says ≤ 6, and RL says rulesets have at most 5
   nesting levels without defining how they are counted. I used **6** (a top-level leaf counts as 1), so a valid
   rule is never rejected.
2. **Candidates that still fail a guard after the retry** are used (BRIEF: keep the best candidate) and cached
   in memory, but **not written to the JSONL cache**. A restart retries them instead of keeping a possibly wrong
   compile forever.
3. **`freeze` is not said** → `false`. The regex sets `freeze` from the presence of "freeze the account" outside
   quotes, and `freeze` on a non-DECLINE decision is forced to `false`. The official R-ATO-03 compile in RL p.8
   omits `freeze`; we always emit `"freeze": false`, as the contract requires.
4. **Outcome regex ambiguity.** If a decision word also appears unquoted inside the condition (for example
   "held"), the regex finds two decisions, does nothing, and the model's answer stands.
5. **"equal to null"** compiles to `eq null`, not `is_missing`. The desk says "is missing or null" for
   `is_missing`. `eq null` never matches, because a null fact counts as missing.
6. **Numbers in the number guard.** A number counts as accounted for when it is a leaf value or list element,
   a keyword's window (`…_45m`), a keyword's filter threshold (`f.small_card_10m` → 100,
   `f.dev_big_60m` → 10000), inside a plain-word enum value (`"60+"`, `"18-25"`), or inside an UNDEFINED note.
   Numbers inside quoted values do not count.
7. **"a transfer"** as the event's kind maps to `event.type eq "TRANSFER"` only when it is said as a separate
   condition. When it is part of a keyword's meaning ("a transfer to a payee they have never paid before") it adds
   no leaf (official Night 0 compile).
8. **Worst-case compile time.** One attempt is at most `NW_COMPILE_TIMEOUT_S` per request, and the SDK may retry
   once, so up to 2 × 6 s. Two attempts gives up to about 24 s in the worst case. `RulesetHandle.get(timeout)`
   still returns at its deadline, so requests are never delayed beyond their budget.

## Requests for the integrator

1. Call `compiler.prefetch(ruleset)` from inside the running event loop (an `async` handler). It needs
   `asyncio.get_running_loop()`. If there is no running loop it logs and does nothing.
2. Loggers: `nightwatch.compiler` (attempts, latency, failures) and `nightwatch.compiler.guards` (outcome
   overrides at WARNING). Please make sure they reach the container logs.
3. `get()` returns fresh deep copies, so the engine may keep or mutate them.
4. pytest-asyncio prints a `asyncio_default_fixture_loop_scope is unset` deprecation warning. If you add pytest
   config (I am not allowed to), set `asyncio_default_fixture_loop_scope = "function"`.
5. **Set `NW_MODEL=gpt-5.4-mini`** (team decision, 19:37) in `.env.example` and in the VPS `.env`; keep
   `NW_REASONING_EFFORT=low`. Please also record it in DECISIONS D13 (I may not edit that file).
6. Keep `./data` mounted (already in compose) so the compile cache survives restarts.
