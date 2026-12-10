# Audit task tracker

Started 20:36 BST, 10 Dec 2026. Hard stop for findings: 21:00. Feature freeze: 21:25. Submission: 21:50.
Status: `[ ]` not started · `[~]` in progress · `[x]` completed · `[!]` failed or blocked.
Results are filled in from the executed tests in `tests/audit/`. Nothing is marked done without running it.

| ID | Area (owner) | Requirement | Spec ref | Priority | Status | Tests | Result | Files | Bugs |
|---|---|---|---|---|---|---|---|---|---|
| A1 | Validation (agent V) | Every 400 code and its body; 400 never uses up a seq; falsy-but-valid values; nullable and optional fields | PS §7, §8.4 | P1 | [x] | tests/audit/test_audit_validation.py | 377 run: 365 pass, 4 fail, 8 skip (spec-ambiguous) | app/validation.py, app/main.py | VAL-01 (P2), VAL-02 (P3) |
| A2 | Ordering, idempotency, concurrency, isolation (agent O) | Seq order; one combined gap timer; stale; duplicates (done and in flight); mismatch; 30-request burst; isolation | PS §6, §8.4 | P0 | [x] | tests/audit/test_audit_ordering.py | 42 run: 41 pass, 1 skip; gap give-up 2.00 s for 1/7/20/jump/non-consecutive gaps | app/session.py | ORD-01..03 (P3) |
| A3 | Ledger and banking (agent L) | 7-step pipeline; HOLD and capacity (Dhaka hour, midnight); verdicts; INTERNAL; FREEZE; confirmed fraud; independent reference ledger | PS §10 | P0 | [x] | tests/audit/test_audit_ledger.py | 37 run: 36 pass, 1 fail (independent reference ledger) | app/pipeline.py, app/ledger.py | LED-01 (P2) |
| A4 | Rule engine, facts and features (agent R) | 93 keywords; window boundaries; Boolean grouping; facts despite stop; null semantics; rule replacement; the three clocks | RL §1.2–1.6, §2; PS §8.2 | P0 | [x] | tests/audit/test_audit_rules_facts.py, audit/RULE_COVERAGE_MATRIX.md | 152 run: 152 pass; all 93 keywords + operators covered | app/features.py, app/facts.py, app/rules/engine.py | RUL-01, RUL-02 (P3) |
| A5 | Compiler (agent C) | LLM faults, voting, stampede, partial rulesets; live wording conventions RL §1.7 | RL §1.7–1.8 | P1 | [!] | tests/audit/test_audit_compiler_faults.py, tests/audit/live_wording.py | 49 fault tests: 44 pass, 5 fail; live 45 new wordings: 45/45 correct when answered (2 lost to 429) | app/rules/compiler.py, prompt.py | CMP-01 (P1), CMP-02/03 (P2), CMP-04..06 (P3) |
| A6 | Deadline, reliability, deployment (agent D) | 8-second rule; no money effect after the deadline; cancellation; memory; production review and live checks | PS §5.1, §12; organizer 8 s note | P0 | [x] | tests/audit/test_audit_deadline.py | 14 run: 14 pass; production live checks pass (Night 0 40/40, HTTP/2 bursts clean) | app/session.py, app/pipeline.py, Dockerfile, compose, Caddyfile | DL-08 (P1 env risk), DL-01 (P2), DL-02..07, DL-09 (P3) |

**Totals (20:47):** 808 tests across tests/unit + tests/audit: 798 pass, 10 fail (all confirmed findings), 9 skipped (spec-ambiguous).
