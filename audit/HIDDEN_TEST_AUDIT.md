# Hidden-test audit: consolidated findings

Six independent audits ran in parallel, 20:36–20:47 BST, 10 Dec 2026. Each derived its expected results from the
official Problem Statement and Rule Language, not from our code. Detailed per-area findings (file:line, scenario,
expected vs actual, root cause) are in [`findings/`](findings/). The test suites are in `tests/audit/`.

## Findings and their status

| ID | Sev | Title | Dimensions | Fix | Regression test | Status |
|---|---|---|---|---|---|---|
| CMP-01 | P1 | A compile failed on a transient API error (429/5xx/timeout) disabled the rule for the rest of the ruleset | Rule engine, Consequences, Facts | `RulesetHandle.get()` re-issues failed compiles once the backoff (3 s) has passed (`app/rules/compiler.py`) | `test_handle_recovers_after_transient_failure`, `test_prefetch_failure_poisons_the_live_handle` | **Fixed** |
| CMP-02 | P2 | No pause between attempts on 429/5xx, so a struggling API was hammered and voting degraded to one vote | Rule engine | Random pause (0.2–0.4 s) before retrying after an API/network error | covered by the fault suite (`test_persistent_fault_is_a_clean_failure[*]`) | **Fixed** |
| CMP-03 | P2 | Coin-flip (1/2) or single-vote (1/1) results were persisted to the JSONL cache | Rule engine | Persist only when at least 2 votes agree (`CompileResult.confident`) | `test_no_majority_result_is_not_persisted_to_jsonl`, `test_single_surviving_vote_is_not_persisted_to_jsonl` | **Fixed** |
| CMP-05 | P3 | A null priority made the sort raise and wiped the whole ruleset | Rule engine | Non-integer priority sorts as 0 (compiler and engine) | `test_bad_priority_type_does_not_wipe_whole_ruleset` | **Fixed** |
| LED-01 / DL-01 | P2 | After an unexpected internal error the fallback answered APPROVE without debiting (ledger ≠ answer) | Ledger | The answer is built before any money moves; the money-out fallback is DECLINE with no effect | `test_fault_injected_error_before_apply_answer_matches_ledger`, `…after_hold_reserve…`, `test_debit_raises_once`, `test_reserve_raises_once_default_hold` | **Fixed** |
| VAL-01 | P2 | A lone surrogate escape (`"\ud800"`) in any string gave HTTP 500 | Validation | `parse_body` re-encodes and answers 400 MALFORMED_JSON | `test_lone_surrogate_escape_does_not_crash[*]` | **Fixed** |
| ORD-01 | P3 | Duplicates and stale copies also extended the gap wait (up to the cap) | Latency only | Only NEW events extend it (`Session.last_arrival`) | `test_duplicates_do_not_extend_the_gap_wait` | **Fixed** |
| DL-09 | P3 | A lazy `import openai` stalled the event loop on the first compile after a restart | Latency only | Imported at startup | — (startup behaviour) | **Fixed** |
| DL-05 | P3 | Docker logs had no rotation over the 48-hour window | Availability | `logging: max-size 20m, max-file 5` in compose | compose config check | **Fixed** |
| VAL-02 | P3 | Integers longer than 4300 digits are rejected as MALFORMED_JSON | Validation (unrealistic) | none (Python limit) | `test_accept_amount_beyond_python_int_digit_limit` (strict xfail) | Accepted |
| DL-08 | P1 risk (env.) | About 190 simultaneous new TLS connections from one client: one request took 11.9 s once | Concurrency | none in the app (the app stayed ≤ 3.3 s); HTTP/2 or keep-alive clients are clean. Suggested VPS check: `nstat` listen-queue overflows | live load tests | Documented |
| DL-02/03/04/06/07 | P3 | Half-applied INTERNAL transfer on an injected exception; gap wait not capped by budget (only if gap ≥ 6.5 s); 503 backstop at 7.5 s server-side; unhealthy container not auto-restarted; Docker-on-boot unverified | — | none; documented | — | Documented |
| ORD-02 | spec-ambiguous | A copy differing only in `received_at` is treated as a duplicate (D6) | Idempotency | team decision | skipped test | Documented |
| ORD-03 | P3 theoretical | A duplicate after a 503 could see the worker's later answer (needs an event loop blocked > 0.5 s) | — | none | — | Documented |
| RUL-01/02, CMP-04/06 | P3 | Unreachable comparisons; no-window features assume increasing ts (guaranteed by spec); a guard-flagged candidate used when all other votes fail; unknown fact → UNDEFINED without retry | — | none | — | Documented |

## What was verified clean (no findings)

- **Ordering:** reversals of 2, 3 and 30 events; random order; RULES_UPDATE, verdicts and SESSION_END arriving
  early.
- **Gaps:** one combined wait (1, 7 and 20 missing, a jump to 50, non-consecutive gaps) of 2.00 s.
- **Stale copies:** late copies of every type change nothing.
- **Duplicates:** byte-identical for every type, including 30 simultaneous copies.
- **PAYLOAD_MISMATCH:** correct against completed, in-flight and buffered events.
- **Rush hour:** no overspend.
- **Isolation:** sessions with identical ids don't interfere.
- **Ledger** (checked against an independent reference model): pipeline precedence; holds; every verdict
  combination; capacity per Dhaka hour across midnight (capacity 0, default HOLD); INTERNAL transfers (including
  circular); FREEZE; confirmed fraud across customers and through rules updates.
- **Facts and features:** all 93 keywords with window edges, current-event inclusion and missing values; strict
  types; the 16 combinations of A∧B∧(C∨D); facts reported despite stop and short-circuiting; history across rules
  updates; `received_at` has no effect.
- **Validation:** every 400 code with its exact body; a 400 never uses up a seq; falsy-but-valid values accepted;
  422 never returned (correct per RL §1.8).
- **Deadline:** the deadline guard holds under every injected fault; cancellations leave no stuck state; one slow
  night doesn't slow another; memory is about 21 KiB per night.
