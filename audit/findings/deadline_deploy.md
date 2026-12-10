# Audit findings: deadline, fault injection, deployment (auditor DL)

Audited 2026-12-10 20:36–21:00 BST. Tests: `tests/audit/test_audit_deadline.py` (14 tests, **14 passed**, 34 s).
No P0 in code: the deadline guard (D21) holds in every injected fault; no money effect after the budget.

## DL-01 — D17 fallback always answers APPROVE, not the rule default (P2)
- Spec: design decision D17 ("money events get the rule default decision, ledger untouched if before step 7").
- Scoring: decision / reason_codes checks of that event; balance checks if the grader's answer was APPROVE (we did not debit).
- Where: `app/session.py:194-201` (`_fallback_body`), called from `app/session.py:182-186`.
- Scenario: any exception inside `pipeline.process` for a money event (injected: `Ledger.debit` / `Ledger.reserve` raise once).
- Expected (D17): decision = ruleset `default.decision` (e.g. HOLD) with ledger untouched.
- Actual: `{"decision":"APPROVE","reason_codes":["NONE"],...,"balance_after":100000}` even when the night default is HOLD; nothing debited although we answer APPROVE; the event IS recorded in history (velocity facts count it). The next event is correct relative to the untouched ledger (99500 after a 500 transfer).
- Root cause: `_fallback_body` hardcodes APPROVE/NONE.
- Fix (smallest): in `_fallback_body` use the night's current default (`session.ruleset_handle` default, or keep `self.default` from start/RULES_UPDATE config) for decision and reason. Only reachable via an internal bug, hence P2.
- Tests: `test_debit_raises_once`, `test_reserve_raises_once_default_hold`.

## DL-02 — Exception inside step 7 keeps a partial money effect (P3)
- Spec: D17 ("ledger untouched if the error happened before step 7"; nothing said about during step 7).
- Scoring: balance_after of later events on both accounts.
- Where: `app/pipeline.py:118-125` (debit, then credit for INTERNAL, no rollback); `app/session.py:182-186`.
- Scenario: INTERNAL transfer A-1 → A-2, `Ledger.credit` raises.
- Expected: all-or-nothing. Actual: A-1 debited 1000 (99000), A-2 not credited (50000), answered APPROVE balance 99000, recorded.
- Root cause: two mutations without a transaction. `credit` is a plain `+=`, so practically unreachable.
- Fix: compute new balances first, then assign both (or try/except restoring A-1). Low priority.
- Test: `test_internal_credit_raises_partial_state`.

## DL-03 — gap wait is not capped by the request budget (P3)
- Spec: SPEC §2 / D7 (cap 4.0 s), D21; 8-second rule.
- Where: `app/session.py:57-59` — `gap_max_s = max(gap_max_s, gap_s)`; `gap_s = gap_timeout_ms/1000 + 0.5`.
- Scenario: a night with `gap_timeout_ms` ≥ 6500 (spec fixtures always use 1500, so only a hypothetical).
- Expected: every event after a gap still answered with a decision. Actual: it waits past its budget, is answered 503 TIMEOUT in time (<7.5 s) and dropped with no effect (verified with budget 1 s, gap 3 s). Safe for the ledger, but all those events lose their checks.
- Fix: `self.gap_max_s = min(max(gap_max_s, self.gap_s), budget_s - 1.5)`.
- Test: `test_gap_longer_than_budget` (passes: safe behaviour).

## DL-04 — 503 backstop fires at budget + 0.5 = 7.5 s server-side (P3)
- Spec: 8-second rule. Where: `app/session.py:126` (`+ 0.5`), `app/config.py` budget 7.0.
- Scenario: the worker is stuck (a `handle.get` that ignores its timeout, or a blocked event loop). Measured client RTT to production from here ≈ 240 ms p50 / 360 ms max, so 7.5 s + RTT ≈ 7.75–7.9 s: thin margin if the grader is further away.
- The normal slow-compile path answers at deadline − 0.3 s = 6.7 s server-side (verified scaled: budget 3 → 2.70 s).
- Fix: use `+ 0.1` in `_wait` (the worker's own guard already stops effects at the deadline), or budget 6.5 s.
- Test: `test_compile_ignoring_timeout_is_dropped_without_effect` (503 at 1.5 s with budget 1 s; no effect after the stuck get finishes).

## DL-05 — docker json-file logs have no rotation (P3, deploy)
- Where: `docker-compose.yml` (no `logging:` on `app` or `caddy`). One INFO line per event (~150 B) — small for 48 h, but unbounded.
- Fix: add to both services `logging: {driver: json-file, options: {max-size: "20m", max-file: "5"}}`. Applying it needs `docker compose up -d` (recreates containers → loses live nights) — do it only if a quiet moment exists, otherwise leave.

## DL-06 — healthcheck does not restart a hung app (P3, deploy)
- Where: `docker-compose.yml` healthcheck. Docker marks the container unhealthy but `restart: unless-stopped` only acts on exit. Acceptable (a hang is unlikely; a restart would lose nights anyway). Note for the operator: check `docker compose ps` for "unhealthy".

## DL-07 — reboot survival depends on docker.service being enabled (P3, deploy)
- `deploy/DEPLOY.md:104` claims containers come back after a VPS reboot; true only if `systemctl is-enabled docker` = enabled. Not verifiable from here; operator should run it once.

## DL-08 — Cold-connection burst: one request took 11.9 s and one event was given up (P1 risk, environmental, not reproduced)
- Spec: 8-second rule; SPEC §2 / D7 (gap give-up).
- Scoring: every check of the late event; balance of later events if the grader counts it as never happened (consistent with us: it was answered 409 STALE_SEQ and never applied).
- Where: network / TLS accept path in front of the app (Caddy :443 on the VPS); not in app code.
- Scenario: `scripts.load_test --nights 5 --burst 30` over HTTP/1.1 with no warm pool = ~190 simultaneous new TLS connections from one client.
- Run 1 (20:42:25): client p50 1486 / p95 3602 / **max 11936 ms**; server-side (Server-Timing) max 3314 ms; problem: `seq 24: 409 STALE_SEQ` (its connection arrived after the 2–4 s gap wait gave it up).
- Run 2 (20:42:54, same load): client max 3562 ms, server max 1947 ms, no problems; local `TcpExtTCPSynRetrans` rose by 2 during the run, i.e. SYN packets are being lost/retried (1 s, 3 s, 7 s back-off explains ~12 s).
- Root cause (likely): SYN loss / accept-queue overflow under a burst of new connections, at the VPS or on the path. The app itself answered within 3.4 s server-side in every run.
- Fix / mitigation (operator, no redeploy needed): on the VPS check `nstat -az TcpExtListenOverflows TcpExtListenDrops` and `ss -lnt sport = :443` before/after a burst; if non-zero raise `sysctl -w net.core.somaxconn=4096 net.ipv4.tcp_max_syn_backlog=8192`. Nothing to change in code. With HTTP/2 or a warm pool (3 nights) client max was 893 ms.
- Test: live `scripts.load_test` runs (see audit/PERFORMANCE_REPORT.md).

## DL-09 — Lazy `import openai` blocks the event loop ~0.4 s on the first LLM compile (P3)
- Spec: 8-second rule / latency isolation (ARCHITECTURE: one process, one loop).
- Where: `app/rules/compiler.py:233-236` (`_get_client` imports `openai` and builds `AsyncOpenAI` inside the running loop).
- Scenario: first rule text not in the compile cache after a process start; every in-flight request of every night stalls while the import runs.
- Measured: `from openai import AsyncOpenAI; AsyncOpenAI(...)` = 418 ms / 381 ms on the audit laptop (VPS likely slower). Once per process lifetime, so impact is small.
- Fix: import `openai` at module top, or call `_get_client()` once in the FastAPI lifespan at startup (only if a redeploy happens anyway before grading).
- Test: measured by a one-line timing command (not in the pytest file).

## Notes (no bug)
- Deadline guard (D21): with a compile that ignores its timeout + a gap, a HOLD-default money event got 503 with no debit, no hold, no capacity used, not in history; the late seq → 409 STALE_SEQ; its re-delivery replays the stored 503; next event balance 100010 proves no effect.
- Multiple pending gaps (seq 2 and 4 missing) do not stack: worst latency 2.00 s (one gap wait).
- Gap 2.0 s + compile that never completes (budget 3 s): 200 in 2.70 s, money applied once.
- Client cancellation (gap wait, rules wait, duplicate wait): `asyncio.shield` keeps the slot; later events processed, no pending slots, all futures resolved, no double application, history [1,2,3,4].
- Isolation: a 30-event burst in session B took 17 ms (p50 8 ms, max 10 ms) while session A was stuck on a never-ending compile and a gap.
- Memory: 2000 sessions × 3 events → +42 MB tracemalloc (~21 KiB/session); eviction (TTL 2 h, idle only, never with pending) keeps it bounded. A recently finished night is not evicted (duplicate replays 200). After eviction a re-delivery gets 400 UNKNOWN_SESSION (acceptable at TTL 2 h).
- Blocking I/O: only the compile-cache JSONL append (`app/rules/compiler.py:140-147`, one ~1–2 KB line per newly compiled text, in the background compile task, not per money event) and stdout logging. Negligible.
- Compiler voting (D22): the third vote is sequential after the first two (`app/rules/compiler.py:299-307`), so a disputed text can take ~2× compile time (worst 2 × 6 s timeout). Money events still answer in budget (they get an incomplete ruleset → default decision), so this is a correctness, not a deadline, risk.

## Tests run
| Test | Result |
|---|---|
| test_slow_compile_honouring_timeout_answers_in_budget | PASS |
| test_compile_ignoring_timeout_is_dropped_without_effect | PASS |
| test_deadline_guard_gap_plus_slow_compile_hold | PASS |
| test_gap_longer_than_budget | PASS |
| test_multiple_pending_gaps_do_not_stack | PASS (2.00 s) |
| test_gap_then_slow_compile_within_budget | PASS (2.70 s) |
| test_cancel_while_waiting_for_gap | PASS |
| test_cancel_while_waiting_for_rules | PASS |
| test_cancel_duplicate_while_original_waits | PASS |
| test_debit_raises_once | PASS (documents DL-01) |
| test_reserve_raises_once_default_hold | PASS (documents DL-01) |
| test_internal_credit_raises_partial_state | PASS (documents DL-02) |
| test_latency_isolation_between_sessions | PASS (17 ms burst) |
| test_memory_2000_sessions_and_eviction | PASS (~21 KiB/session) |
| Live: replay night_0 | 40/40 |
| Live: load_test 3 nights × burst 30, HTTP/2 | 108 req, no problems |
| Live: load_test 3 nights × burst 30, HTTP/1.1 cold | 108 req, no problems, max 3.7 s |
| Live: load_test 5 nights × burst 30, HTTP/1.1 cold (×2) | run 1: 1 STALE_SEQ, max 11.9 s (DL-08); run 2: no problems, max 3.6 s |
| Live: 20 sequential money events, gap scenario, 5 validation cases, TLS, redirect | all as expected |
