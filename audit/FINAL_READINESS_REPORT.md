# Final readiness report

As of 21:05 BST, 10 Dec 2026. Submission lock: 22:00.

## Tests

| Suite | Executed | Pass | Fail | Skipped / xfail |
|---|---|---|---|---|
| `tests/unit` (engine, validation, ordering, ledger, features, compiler, voting, Night 0, synthetic nights) | 147 | 147 | 0 | 0 |
| `tests/audit` (6 independent audits) | 671 | 661 | 0 | 9 spec-ambiguous skips, 1 accepted xfail |
| **Total `pytest -q`** | **818** | **808** | **0** | **9 + 1** |
| Live: Night 0 on production | 40 checks | 40 | 0 | — |
| Live: LLM nights on production | 146 checks | 146 | 0 | — |
| Live: demo rehearsal on production | 26 checks | 26 | 0 | — |
| Live: compiler wording (real gpt-5.4-mini) | 45 new + 57 + 16 | all that returned are correct by meaning | 0 mistranslations | 2 lost to 429 (fixed by CMP-01/02) |

## Issues

- **Confirmed P0:** none.
- **Confirmed P1:** CMP-01, fixed with a regression test.
- **P1 environmental risk:** DL-08 (a storm of new TLS connections from one client). Documented.

Details: [`HIDDEN_TEST_AUDIT.md`](HIDDEN_TEST_AUDIT.md).

## Acceptance criteria (audit brief §56)

Each row was verified by executed tests:

| Area | Covered | Status |
|---|---|---|
| Ordering and duplicates | Night 0; the out-of-order wave; all event types; all validation codes; 400 doesn't use up its seq; never 422 (RL §1.8); combined gap timer; stale; payload mismatch; done and in-flight duplicates; 30-event rush; no double debit; no negative balance | ✅ |
| Ledger | INTERNAL; HOLD; capacity and midnight; analyst settlement; confirmed fraud; FREEZE; pipeline precedence | ✅ |
| Rules and facts | rule replacement; all 93 keywords; Boolean grouping; priority, decision, stop and continue; required facts; window edges; null semantics | ✅ |
| Reliability | session isolation; cancellation; no late money commits (deadline guard); all measured requests < 8 s; no LLM calls on money events | ✅ |
| Deployment | single worker, no replicas; public HTTPS; health endpoint; 48 h configuration reviewed; approved fixes have regression tests | ✅ |
| Final deployment verified | `0493a8f` live at 21:03 (fix fingerprint probe → 400 MALFORMED_JSON); Night 0 40/40, demo rehearsal 26/26, live LLM nights 146/146, HTTP/2 6×30 burst clean (server max 0.89 s) | ✅ |

## Remaining risks

- **LLM availability and quota during the 48 h window:** mitigated by the cache, voting and retries; the key has
  2M tokens/min.
- **A VPS reboot:** check `systemctl is-enabled docker`.
- **Spec ambiguities where the team picked a reading** (README, "Design decisions"): D2 (most severe wins), D3 (reason
  order), D6 (received_at ignored for duplicates).

## Readiness

**Ready to submit.** Production runs `0493a8f` and passed the final live check at 21:04.
