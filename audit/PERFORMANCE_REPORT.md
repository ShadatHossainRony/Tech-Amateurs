# Performance report (deadline auditor, 2026-12-10 20:37–20:43 BST)

Target: https://tech-amateurs.shadathossainrony.dev (Caddy 2 → uvicorn, 1 worker; `via: 1.1 Caddy`, `server: uvicorn`).
Client: the audit laptop (Bangladesh), so client latency includes ~240 ms network RTT + TLS. Server-side = `Server-Timing: app;dur=` (handler start → response; includes waiting for order and rules, excludes TLS/Caddy/queueing before the handler).
Live requests used: ≈ 660 (limit 800). All sessions unique (`AUDIT-DL-*`, `LOAD-*`, replay ids). No restarts.

## Live results
| Check | n | Client p50 / p95 / max | Server-side p50 / p95 / max | Result |
|---|---|---|---|---|
| `GET /health` | 1 | 653 ms (new TLS conn) | – | 200 `{"status":"ok"}` |
| HTTP → HTTPS | 1 | – | – | 308 → https://…/health (Caddy) |
| Replay `night_0.json` | 40 checks | – | – | **40/40** |
| 20 sequential money events, one session, HTTP/2 warm conn | 20 | 239 / 302 / 362 ms | 2.4 / 15.5 / 43.2 ms | all 200, balances 99900 → 98000 |
| Gap: seq 3 sent, seq 2 missing (gap_timeout 1500 ms) | 1 | 2.21 s | 2003 ms | 200 APPROVE after give-up (1.5 + 0.5 s) |
| Late seq 2 after give-up | 1 | – | – | 409 `{"error":"STALE_SEQ"}` |
| Duplicate seq 3 | 1 | – | – | 200, same balance 99900 |
| load_test 3 nights × 30, HTTP/2 | 108 | 731 / 890 / 893 ms | 231 / 369 / 411 ms | no problems |
| load_test 3 nights × 30, HTTP/1.1 cold | 108 | 1717 / 2090 / 3671 ms | 765 / 1207 / 1804 ms | no problems |
| load_test 5 nights × 30, HTTP/1.1 cold, run 1 | 180 | 1486 / 3602 / **11936** ms | 279 / 2782 / 3314 ms | **1 × 409 STALE_SEQ** (DL-08) |
| load_test 5 nights × 30, HTTP/1.1 cold, run 2 | 180 | 1747 / 2609 / 3562 ms | 669 / 1864 / 1947 ms | no problems |

Load-test bursts are sent all at once in shuffled order, so server-side time there is mostly waiting for earlier seqs (ordering), not compute. Per-event compute is ~2 ms (sequential test).

Validation bodies (exact):
- malformed JSON → `400 {"error":"MALFORMED_JSON"}`
- negative amount → `400 {"error":"INVALID_FIELD"}`
- missing `account_id` → `400 {"error":"MISSING_FIELD"}`
- unknown session → `400 {"error":"UNKNOWN_SESSION"}`
- same seq, different amount → `409 {"error":"PAYLOAD_MISMATCH"}`

TLS: Let's Encrypt (YE1), notBefore 2026-12-10 12:49 GMT, **notAfter 2027-03-10** — valid for the whole 48 h window.

## Local fault injection (tests/audit/test_audit_deadline.py, 14/14 pass)
| Scenario | Measured |
|---|---|
| Compile never finishes, honours timeout (budget 2 s) | 200 within 2.5 s, money applied once |
| Compile ignores its timeout (budget 1 s) | 503 TIMEOUT at ≤1.7 s, no money effect after the stuck get returns |
| Gap 2.0 s + never-finishing compile (budget 3 s) | 200 in 2.70 s (= deadline − 0.3 s) |
| Two pending gaps (seq 2 and 4 missing), production gap params | worst 2.00 s (no stacking) |
| Session A stuck (compile + gap) while session B bursts 30 events | B: 17 ms total, p50 8 ms, max 10 ms |
| 2000 sessions × 3 events | +42 MB tracemalloc ≈ 21 KiB/session |

Scaled to production (budget 7 s): normal slow-compile answer at 6.7 s server-side; 503 backstop at 7.5 s server-side (only if the worker is stuck). With ~0.25–0.36 s RTT the backstop lands at ≈7.8–7.9 s client-side (DL-04).
