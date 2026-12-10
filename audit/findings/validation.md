# Audit: validation and API contract (PS §7, §8.4)

Auditor: validation. Test file: `tests/audit/test_audit_validation.py` (377 tests).
Run: `.venv/bin/python -m pytest -q tests/audit/test_audit_validation.py` → **365 PASS, 4 FAIL, 8 SKIP** (20:42 BST).

Summary: every 400 code in PS §8.4 returns the exact status and exact body `{"error": CODE}` for all the cases
in the brief: 20 malformed bodies, every envelope, type and nested required field (absent and null), 17 timestamp
shapes on `ts` and `received_at`, amounts, seq, enums, first_seen, nested objects of the wrong type, unknown type,
session and account. All required "must accept" cases pass. The sequence rules hold: a 400 does not take its
seq's turn, is answered at once even while seq 3 waits, never changes balances, and an uncorrected invalid seq is
given up by the gap timer (a later valid copy gets `409 STALE_SEQ`). No code path returns 422: there is no `422`
or `COMPILATION_FAILED` anywhere under `app/`, and uncompilable rules ACK with 200 (D5).
Only two confirmed bugs, both on inputs the grader is very unlikely to send.

---

## VAL-01: lone UTF-16 surrogate escape in any string gives HTTP 500 (P2)

- **Spec:** PS §8.4 (every answer must be a graded status), PS §5 / SPEC §1 ("any other status … every check on
  that event fails"); design decision D17 ("never crash").
- **Scoring:** correctness checks of that event (all fail on a 500). No state or money effect: the crash happens
  before `manager.handle`, so the night is not touched (verified: a clean seq 2 afterwards would still work).
- **Where:** `app/session.py:36` (`raw.encode("utf-8")` in `fingerprint`), called from `app/main.py:76`, which has no
  exception guard. `app/validation.py:159` accepts the string because Python's `json` decodes `"\ud800"` into a lone
  surrogate code point.
- **Scenario:** `TRANSFER` with `"memo": "\ud800"` (or `geo`, or a `SESSION_START` with such a `session_id`).
- **Expected:** a graded answer: `400 {"error":"MALFORMED_JSON"}` (the text is not valid Unicode) or normal
  processing. **Actual:** `500 Internal Server Error` (plain text), `UnicodeEncodeError: surrogates not allowed`.
- **Note:** a proper surrogate *pair* (emoji sent by an `ensure_ascii` encoder, `"😀"`), escaped Bangla
  and raw UTF-8 emoji/Bangla all work (`test_accept_unicode_memo`, PASS). Only an unpaired surrogate crashes, so the
  real-world risk is low; memo is free customer text, though, so an adversarial grader could try it.
- **Smallest fix:** in `parse_body` after `json.loads`:
  `try: json.dumps(obj, ensure_ascii=False).encode("utf-8")` / `except UnicodeEncodeError: raise ApiError(400, "MALFORMED_JSON")`.
  Belt and braces: wrap the body of `decide()` after `validate` in `try/except Exception` and answer a graded body
  (D17) instead of a 500.
- **Tests:** `test_lone_surrogate_escape_does_not_crash[memo-…]`, `[geo-…]`, `[session_id-None]` (FAIL).

## VAL-02: an integer of more than 4300 digits gives MALFORMED_JSON (P3)

- **Spec:** PS §7.4 (`amount`: positive whole Taka, no upper bound); PS §8.4 (MALFORMED_JSON only for bodies that
  are not valid JSON).
- **Scoring:** that event only; practically unreachable (a grader will not send a 5000-digit amount).
- **Where:** `app/validation.py:159-161`: Python 3.12's integer string-conversion limit (4300 digits) makes
  `json.loads` raise `ValueError`, which is caught as `MALFORMED_JSON`.
- **Scenario:** `TRANSFER` with `amount` = 5000 nines. **Expected:** `200`, `DECLINE INSUFFICIENT_FUNDS`, balance unchanged.
  **Actual:** `400 {"error":"MALFORMED_JSON"}`. A 30-digit amount works (`test_accept_huge_amount_integer`, PASS).
- **Fix:** none recommended before the deadline (raising the limit re-opens a CPU DoS). Accept as known.
- **Test:** `test_accept_amount_beyond_python_int_digit_limit` (FAIL).

---

## Risks and notes (not bugs)

### RISK-1: `received_at` earlier than `ts` gives `INVALID_FIELD` (team choice, `app/validation.py:178`)
PS §7.2: received_at is "Never earlier than ts". Judgment: **safe to keep.** In a valid grader event it never
happens (the spec guarantees it), so rejecting costs nothing on valid traffic. If the grader does send one on purpose,
it is an "impossible value", and INVALID_FIELD is the code PS §8.4 gives for that. The only loss would come from a
grader whose generator breaks its own guarantee on a *valid* event: then we would 400 an event the reference
processes, and our ledger would diverge. That is unlikely. Equal and later values are accepted
(`test_received_at_equal_and_later_accepted`, PASS). Tests: `test_invalid_received_at_before_ts_team_choice` (PASS).

### SPEC_AMBIGUOUS (8 skipped tests: `test_ambiguous_impossible_values`)
PS §8.4 names only amount, rail and timestamp as examples of "impossible value … and so on". Current behaviour,
recorded by a probe:

| Input | Actual |
|---|---|
| `customer.account_age_days = -1` | 200, processed |
| `customer.last_active_days = -1` | 200, processed |
| `customer.avg_monthly_out = -1` ("can be 0" implies ≥ 0) | 200, processed |
| `config.hold_capacity_per_hour = -1` | 200 ACK |
| `config.gap_timeout_ms = -1` | 200 ACK |
| `config.accounts[0].balance = -1` | 200 ACK |
| `ANALYST_VERDICT.ref_seq = 0` | 200 ACK |
| `config.accounts = [null]` | 400 MISSING_FIELD |

If the team wants to be stricter, the cheapest candidate is `avg_monthly_out < 0` → INVALID_FIELD, because the spec
names its range. All the others are guesses; leaving them as they are is reasonable.

### Validation choices checked against the official text (no contradiction found)
- `type` of a non-string JSON type (`7`, `["TRANSFER"]`) → INVALID_FIELD (wrong type); unknown string → UNKNOWN_TYPE.
- INTERNAL transfer to an `X-` payee → UNKNOWN_ACCOUNT (the payee is not in config.accounts); NPSB to an unknown `A-`
  account → accepted (UNKNOWN_ACCOUNT covers only INTERNAL counterparties); BENEFICIARY_ADD of an unknown `A-` → ACK.
- The ruleset inside `config.rules` / `rules` is checked only to be an object. RL §1.1: "You never need to validate a
  ruleset", so this is correct.
- A failed (400) SESSION_START does not create the night: the next event gets UNKNOWN_SESSION, and a corrected start works.
- A UTF-8 BOM before the JSON is accepted (RFC 8259 allows ignoring it).
- D5 (never 422) is consistent with RL §1.8 ("The expected answer is always the ACK, so a 422 fails that event's
  checks"). `test_no_422_on_uncompilable_session_start` and `…_rules_update` PASS, and later money events still work.

### HTTP layer (informational; the grader only POSTs /decide and GETs /health)
| Request | Status / body |
|---|---|
| GET /health | 200 `{"status":"ok"}` |
| GET, PUT, DELETE, PATCH, OPTIONS /decide | 405 `{"detail":"Method Not Allowed"}` |
| POST /nope, GET / | 404 `{"detail":"Not Found"}` |
| POST /health | 405 |
| HEAD /health | 405 (FastAPI `@app.get` does not add HEAD; matters only if an uptime probe uses HEAD) |
| GET or POST /decide/ (trailing slash) | 307 redirect to /decide (httpx does not follow redirects by default) |
| POST /decide with `Content-Type: text/plain` | processed normally (the raw body is parsed) |

Nothing crashes (all < 500) except VAL-01.

---

## Test results
Totals: 365 PASS, 4 FAIL, 8 SKIP (377 tests)

| Test | Result |
|---|---|
| `test_malformed_json[empty]` | PASS |
| `test_malformed_json[whitespace]` | PASS |
| `test_malformed_json[truncated]` | PASS |
| `test_malformed_json[open_brace]` | PASS |
| `test_malformed_json[array]` | PASS |
| `test_malformed_json[array_of_obj]` | PASS |
| `test_malformed_json[string]` | PASS |
| `test_malformed_json[number]` | PASS |
| `test_malformed_json[null]` | PASS |
| `test_malformed_json[true]` | PASS |
| `test_malformed_json[nan_value]` | PASS |
| `test_malformed_json[infinity]` | PASS |
| `test_malformed_json[neg_infinity]` | PASS |
| `test_malformed_json[single_quotes]` | PASS |
| `test_malformed_json[trailing_comma]` | PASS |
| `test_malformed_json[trailing_garbage]` | PASS |
| `test_malformed_json[two_objects]` | PASS |
| `test_malformed_json[invalid_utf8]` | PASS |
| `test_malformed_json[lone_continuation]` | PASS |
| `test_malformed_json[deep_nesting]` | PASS |
| `test_malformed_nan_amount_in_full_event` | PASS |
| `test_malformed_json_does_not_need_content_type` | PASS |
| `test_missing_envelope[session_id-absent]` | PASS |
| `test_missing_envelope[session_id-null]` | PASS |
| `test_missing_envelope[seq-absent]` | PASS |
| `test_missing_envelope[seq-null]` | PASS |
| `test_missing_envelope[type-absent]` | PASS |
| `test_missing_envelope[type-null]` | PASS |
| `test_missing_envelope[ts-absent]` | PASS |
| `test_missing_envelope[ts-null]` | PASS |
| `test_missing_envelope[received_at-absent]` | PASS |
| `test_missing_envelope[received_at-null]` | PASS |
| `test_missing_type_field[SESSION_START-config-absent]` | PASS |
| `test_missing_type_field[SESSION_START-config-null]` | PASS |
| `test_missing_type_field[RULES_UPDATE-rules-absent]` | PASS |
| `test_missing_type_field[RULES_UPDATE-rules-null]` | PASS |
| `test_missing_type_field[ANALYST_VERDICT-ref_seq-absent]` | PASS |
| `test_missing_type_field[ANALYST_VERDICT-ref_seq-null]` | PASS |
| `test_missing_type_field[ANALYST_VERDICT-verdict-absent]` | PASS |
| `test_missing_type_field[ANALYST_VERDICT-verdict-null]` | PASS |
| `test_missing_type_field[LOGIN-customer-absent]` | PASS |
| `test_missing_type_field[LOGIN-customer-null]` | PASS |
| `test_missing_type_field[LOGIN-device_id-absent]` | PASS |
| `test_missing_type_field[LOGIN-device_id-null]` | PASS |
| `test_missing_type_field[LOGIN-geo-absent]` | PASS |
| `test_missing_type_field[LOGIN-geo-null]` | PASS |
| `test_missing_type_field[LOGIN-success-absent]` | PASS |
| `test_missing_type_field[LOGIN-success-null]` | PASS |
| `test_missing_type_field[DEVICE_CHANGE-customer-absent]` | PASS |
| `test_missing_type_field[DEVICE_CHANGE-customer-null]` | PASS |
| `test_missing_type_field[DEVICE_CHANGE-old_device_id-absent]` | PASS |
| `test_missing_type_field[DEVICE_CHANGE-old_device_id-null]` | PASS |
| `test_missing_type_field[DEVICE_CHANGE-new_device_id-absent]` | PASS |
| `test_missing_type_field[DEVICE_CHANGE-new_device_id-null]` | PASS |
| `test_missing_type_field[SIM_SWAP-customer-absent]` | PASS |
| `test_missing_type_field[SIM_SWAP-customer-null]` | PASS |
| `test_missing_type_field[PASSWORD_RESET-customer-absent]` | PASS |
| `test_missing_type_field[PASSWORD_RESET-customer-null]` | PASS |
| `test_missing_type_field[PASSWORD_RESET-device_id-absent]` | PASS |
| `test_missing_type_field[PASSWORD_RESET-device_id-null]` | PASS |
| `test_missing_type_field[PASSWORD_RESET-method-absent]` | PASS |
| `test_missing_type_field[PASSWORD_RESET-method-null]` | PASS |
| `test_missing_type_field[BENEFICIARY_ADD-customer-absent]` | PASS |
| `test_missing_type_field[BENEFICIARY_ADD-customer-null]` | PASS |
| `test_missing_type_field[BENEFICIARY_ADD-beneficiary-absent]` | PASS |
| `test_missing_type_field[BENEFICIARY_ADD-beneficiary-null]` | PASS |
| `test_missing_type_field[SALARY_CREDIT-customer-absent]` | PASS |
| `test_missing_type_field[SALARY_CREDIT-customer-null]` | PASS |
| `test_missing_type_field[SALARY_CREDIT-account_id-absent]` | PASS |
| `test_missing_type_field[SALARY_CREDIT-account_id-null]` | PASS |
| `test_missing_type_field[SALARY_CREDIT-amount-absent]` | PASS |
| `test_missing_type_field[SALARY_CREDIT-amount-null]` | PASS |
| `test_missing_type_field[SALARY_CREDIT-source-absent]` | PASS |
| `test_missing_type_field[SALARY_CREDIT-source-null]` | PASS |
| `test_missing_type_field[REMITTANCE_IN-customer-absent]` | PASS |
| `test_missing_type_field[REMITTANCE_IN-customer-null]` | PASS |
| `test_missing_type_field[REMITTANCE_IN-account_id-absent]` | PASS |
| `test_missing_type_field[REMITTANCE_IN-account_id-null]` | PASS |
| `test_missing_type_field[REMITTANCE_IN-amount-absent]` | PASS |
| `test_missing_type_field[REMITTANCE_IN-amount-null]` | PASS |
| `test_missing_type_field[REMITTANCE_IN-source_country-absent]` | PASS |
| `test_missing_type_field[REMITTANCE_IN-source_country-null]` | PASS |
| `test_missing_type_field[TRANSFER-customer-absent]` | PASS |
| `test_missing_type_field[TRANSFER-customer-null]` | PASS |
| `test_missing_type_field[TRANSFER-account_id-absent]` | PASS |
| `test_missing_type_field[TRANSFER-account_id-null]` | PASS |
| `test_missing_type_field[TRANSFER-amount-absent]` | PASS |
| `test_missing_type_field[TRANSFER-amount-null]` | PASS |
| `test_missing_type_field[TRANSFER-rail-absent]` | PASS |
| `test_missing_type_field[TRANSFER-rail-null]` | PASS |
| `test_missing_type_field[TRANSFER-device_id-absent]` | PASS |
| `test_missing_type_field[TRANSFER-device_id-null]` | PASS |
| `test_missing_type_field[TRANSFER-geo-absent]` | PASS |
| `test_missing_type_field[TRANSFER-geo-null]` | PASS |
| `test_missing_type_field[TRANSFER-counterparty-absent]` | PASS |
| `test_missing_type_field[TRANSFER-counterparty-null]` | PASS |
| `test_missing_type_field[MFS_CASHOUT-customer-absent]` | PASS |
| `test_missing_type_field[MFS_CASHOUT-customer-null]` | PASS |
| `test_missing_type_field[MFS_CASHOUT-account_id-absent]` | PASS |
| `test_missing_type_field[MFS_CASHOUT-account_id-null]` | PASS |
| `test_missing_type_field[MFS_CASHOUT-amount-absent]` | PASS |
| `test_missing_type_field[MFS_CASHOUT-amount-null]` | PASS |
| `test_missing_type_field[MFS_CASHOUT-agent_id-absent]` | PASS |
| `test_missing_type_field[MFS_CASHOUT-agent_id-null]` | PASS |
| `test_missing_type_field[MFS_CASHOUT-geo-absent]` | PASS |
| `test_missing_type_field[MFS_CASHOUT-geo-null]` | PASS |
| `test_missing_type_field[CARD_TXN-customer-absent]` | PASS |
| `test_missing_type_field[CARD_TXN-customer-null]` | PASS |
| `test_missing_type_field[CARD_TXN-account_id-absent]` | PASS |
| `test_missing_type_field[CARD_TXN-account_id-null]` | PASS |
| `test_missing_type_field[CARD_TXN-amount-absent]` | PASS |
| `test_missing_type_field[CARD_TXN-amount-null]` | PASS |
| `test_missing_type_field[CARD_TXN-card_id-absent]` | PASS |
| `test_missing_type_field[CARD_TXN-card_id-null]` | PASS |
| `test_missing_type_field[CARD_TXN-merchant-absent]` | PASS |
| `test_missing_type_field[CARD_TXN-merchant-null]` | PASS |
| `test_missing_type_field[CARD_TXN-entry_mode-absent]` | PASS |
| `test_missing_type_field[CARD_TXN-entry_mode-null]` | PASS |
| `test_missing_type_field[BILL_PAY-customer-absent]` | PASS |
| `test_missing_type_field[BILL_PAY-customer-null]` | PASS |
| `test_missing_type_field[BILL_PAY-account_id-absent]` | PASS |
| `test_missing_type_field[BILL_PAY-account_id-null]` | PASS |
| `test_missing_type_field[BILL_PAY-amount-absent]` | PASS |
| `test_missing_type_field[BILL_PAY-amount-null]` | PASS |
| `test_missing_type_field[BILL_PAY-biller_category-absent]` | PASS |
| `test_missing_type_field[BILL_PAY-biller_category-null]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-id-absent]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-id-null]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-segment-absent]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-segment-null]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-age_band-absent]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-age_band-null]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-account_age_days-absent]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-account_age_days-null]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-last_active_days-absent]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-last_active_days-null]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-avg_monthly_out-absent]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-avg_monthly_out-null]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-home_geo-absent]` | PASS |
| `test_missing_nested_field[TRANSFER-customer-home_geo-null]` | PASS |
| `test_missing_nested_field[LOGIN-customer-id-absent]` | PASS |
| `test_missing_nested_field[LOGIN-customer-id-null]` | PASS |
| `test_missing_nested_field[LOGIN-customer-segment-absent]` | PASS |
| `test_missing_nested_field[LOGIN-customer-segment-null]` | PASS |
| `test_missing_nested_field[TRANSFER-counterparty-account_id-absent]` | PASS |
| `test_missing_nested_field[TRANSFER-counterparty-account_id-null]` | PASS |
| `test_missing_nested_field[TRANSFER-counterparty-bank-absent]` | PASS |
| `test_missing_nested_field[TRANSFER-counterparty-bank-null]` | PASS |
| `test_missing_nested_field[TRANSFER-counterparty-name-absent]` | PASS |
| `test_missing_nested_field[TRANSFER-counterparty-name-null]` | PASS |
| `test_missing_nested_field[TRANSFER-counterparty-first_seen-absent]` | PASS |
| `test_missing_nested_field[TRANSFER-counterparty-first_seen-null]` | PASS |
| `test_missing_nested_field[CARD_TXN-merchant-id-absent]` | PASS |
| `test_missing_nested_field[CARD_TXN-merchant-id-null]` | PASS |
| `test_missing_nested_field[CARD_TXN-merchant-category-absent]` | PASS |
| `test_missing_nested_field[CARD_TXN-merchant-category-null]` | PASS |
| `test_missing_nested_field[CARD_TXN-merchant-country-absent]` | PASS |
| `test_missing_nested_field[CARD_TXN-merchant-country-null]` | PASS |
| `test_missing_nested_field[BENEFICIARY_ADD-beneficiary-account_id-absent]` | PASS |
| `test_missing_nested_field[BENEFICIARY_ADD-beneficiary-account_id-null]` | PASS |
| `test_missing_nested_field[BENEFICIARY_ADD-beneficiary-bank-absent]` | PASS |
| `test_missing_nested_field[BENEFICIARY_ADD-beneficiary-bank-null]` | PASS |
| `test_missing_nested_field[BENEFICIARY_ADD-beneficiary-name-absent]` | PASS |
| `test_missing_nested_field[BENEFICIARY_ADD-beneficiary-name-null]` | PASS |
| `test_missing_nested_field[SESSION_START-config-night_start-absent]` | PASS |
| `test_missing_nested_field[SESSION_START-config-night_start-null]` | PASS |
| `test_missing_nested_field[SESSION_START-config-night_end-absent]` | PASS |
| `test_missing_nested_field[SESSION_START-config-night_end-null]` | PASS |
| `test_missing_nested_field[SESSION_START-config-hold_capacity_per_hour-absent]` | PASS |
| `test_missing_nested_field[SESSION_START-config-hold_capacity_per_hour-null]` | PASS |
| `test_missing_nested_field[SESSION_START-config-gap_timeout_ms-absent]` | PASS |
| `test_missing_nested_field[SESSION_START-config-gap_timeout_ms-null]` | PASS |
| `test_missing_nested_field[SESSION_START-config-accounts-absent]` | PASS |
| `test_missing_nested_field[SESSION_START-config-accounts-null]` | PASS |
| `test_missing_nested_field[SESSION_START-config-rules-absent]` | PASS |
| `test_missing_nested_field[SESSION_START-config-rules-null]` | PASS |
| `test_missing_nested_field[SESSION_START-config-accounts-0-account_id-absent]` | PASS |
| `test_missing_nested_field[SESSION_START-config-accounts-0-account_id-null]` | PASS |
| `test_missing_nested_field[SESSION_START-config-accounts-0-customer_id-absent]` | PASS |
| `test_missing_nested_field[SESSION_START-config-accounts-0-customer_id-null]` | PASS |
| `test_missing_nested_field[SESSION_START-config-accounts-0-balance-absent]` | PASS |
| `test_missing_nested_field[SESSION_START-config-accounts-0-balance-null]` | PASS |
| `test_missing_field_session_start_seq1_without_config_creates_no_session` | PASS |
| `test_invalid_envelope_timestamp[Z-ts]` | PASS |
| `test_invalid_envelope_timestamp[Z-received_at]` | PASS |
| `test_invalid_envelope_timestamp[utc_offset-ts]` | PASS |
| `test_invalid_envelope_timestamp[utc_offset-received_at]` | PASS |
| `test_invalid_envelope_timestamp[plus0500-ts]` | PASS |
| `test_invalid_envelope_timestamp[plus0500-received_at]` | PASS |
| `test_invalid_envelope_timestamp[fractional-ts]` | PASS |
| `test_invalid_envelope_timestamp[fractional-received_at]` | PASS |
| `test_invalid_envelope_timestamp[no_seconds-ts]` | PASS |
| `test_invalid_envelope_timestamp[no_seconds-received_at]` | PASS |
| `test_invalid_envelope_timestamp[no_colon_offset-ts]` | PASS |
| `test_invalid_envelope_timestamp[no_colon_offset-received_at]` | PASS |
| `test_invalid_envelope_timestamp[no_offset-ts]` | PASS |
| `test_invalid_envelope_timestamp[no_offset-received_at]` | PASS |
| `test_invalid_envelope_timestamp[space-ts]` | PASS |
| `test_invalid_envelope_timestamp[space-received_at]` | PASS |
| `test_invalid_envelope_timestamp[lower_t-ts]` | PASS |
| `test_invalid_envelope_timestamp[lower_t-received_at]` | PASS |
| `test_invalid_envelope_timestamp[feb30-ts]` | PASS |
| `test_invalid_envelope_timestamp[feb30-received_at]` | PASS |
| `test_invalid_envelope_timestamp[month13-ts]` | PASS |
| `test_invalid_envelope_timestamp[month13-received_at]` | PASS |
| `test_invalid_envelope_timestamp[hour25-ts]` | PASS |
| `test_invalid_envelope_timestamp[hour25-received_at]` | PASS |
| `test_invalid_envelope_timestamp[leap_second-ts]` | PASS |
| `test_invalid_envelope_timestamp[leap_second-received_at]` | PASS |
| `test_invalid_envelope_timestamp[date_only-ts]` | PASS |
| `test_invalid_envelope_timestamp[date_only-received_at]` | PASS |
| `test_invalid_envelope_timestamp[empty-ts]` | PASS |
| `test_invalid_envelope_timestamp[empty-received_at]` | PASS |
| `test_invalid_envelope_timestamp[epoch_int-ts]` | PASS |
| `test_invalid_envelope_timestamp[epoch_int-received_at]` | PASS |
| `test_invalid_envelope_timestamp[garbage-ts]` | PASS |
| `test_invalid_envelope_timestamp[garbage-received_at]` | PASS |
| `test_invalid_field[TRANSFER-session_id-123]` | PASS |
| `test_invalid_field[TRANSFER-seq-0]` | PASS |
| `test_invalid_field[TRANSFER-seq--1]` | PASS |
| `test_invalid_field[TRANSFER-seq-2.5]` | PASS |
| `test_invalid_field[TRANSFER-seq-2.0]` | PASS |
| `test_invalid_field[TRANSFER-seq-True]` | PASS |
| `test_invalid_field[TRANSFER-seq-'2']` | PASS |
| `test_invalid_field[TRANSFER-type-7]` | PASS |
| `test_invalid_field[TRANSFER-type-['TRANSFER']]` | PASS |
| `test_invalid_field[TRANSFER-amount-0]` | PASS |
| `test_invalid_field[TRANSFER-amount--5]` | PASS |
| `test_invalid_field[TRANSFER-amount-100.5]` | PASS |
| `test_invalid_field[TRANSFER-amount-1000.0]` | PASS |
| `test_invalid_field[TRANSFER-amount-True]` | PASS |
| `test_invalid_field[TRANSFER-amount-'1000']` | PASS |
| `test_invalid_field[SALARY_CREDIT-amount-0]` | PASS |
| `test_invalid_field[SALARY_CREDIT-amount--1]` | PASS |
| `test_invalid_field[REMITTANCE_IN-amount-5.5]` | PASS |
| `test_invalid_field[MFS_CASHOUT-amount-False]` | PASS |
| `test_invalid_field[CARD_TXN-amount-'5']` | PASS |
| `test_invalid_field[BILL_PAY-amount-0]` | PASS |
| `test_invalid_field[TRANSFER-rail-'SWIFT']` | PASS |
| `test_invalid_field[TRANSFER-rail-'npsb']` | PASS |
| `test_invalid_field[TRANSFER-rail-'']` | PASS |
| `test_invalid_field[TRANSFER-customer.segment-'STUDENTS']` | PASS |
| `test_invalid_field[TRANSFER-customer.segment-'salaried']` | PASS |
| `test_invalid_field[TRANSFER-customer.age_band-'60-']` | PASS |
| `test_invalid_field[TRANSFER-customer.age_band-'61+']` | PASS |
| `test_invalid_field[CARD_TXN-entry_mode-'CHIP']` | PASS |
| `test_invalid_field[CARD_TXN-entry_mode-'online']` | PASS |
| `test_invalid_field[ANALYST_VERDICT-verdict-'MAYBE']` | PASS |
| `test_invalid_field[ANALYST_VERDICT-verdict-'fraud']` | PASS |
| `test_invalid_field[ANALYST_VERDICT-ref_seq-'1']` | PASS |
| `test_invalid_field[ANALYST_VERDICT-ref_seq-1.5]` | PASS |
| `test_invalid_field[ANALYST_VERDICT-ref_seq-True]` | PASS |
| `test_invalid_field[LOGIN-success-'false']` | PASS |
| `test_invalid_field[LOGIN-success-0]` | PASS |
| `test_invalid_field[LOGIN-device_id-5]` | PASS |
| `test_invalid_field[LOGIN-geo-['Dhaka']]` | PASS |
| `test_invalid_field[TRANSFER-account_id-1]` | PASS |
| `test_invalid_field[TRANSFER-device_id-99]` | PASS |
| `test_invalid_field[TRANSFER-memo-5]` | PASS |
| `test_invalid_field[TRANSFER-memo-{'text': 'x'}]` | PASS |
| `test_invalid_field[TRANSFER-customer.account_age_days-'1000']` | PASS |
| `test_invalid_field[TRANSFER-customer.last_active_days-1.5]` | PASS |
| `test_invalid_field[TRANSFER-customer.avg_monthly_out-True]` | PASS |
| `test_invalid_field[TRANSFER-customer.id-1]` | PASS |
| `test_invalid_field[TRANSFER-customer.home_geo-1]` | PASS |
| `test_invalid_field[PASSWORD_RESET-method-1]` | PASS |
| `test_invalid_field[DEVICE_CHANGE-new_device_id-False]` | PASS |
| `test_invalid_field[SALARY_CREDIT-source-3]` | PASS |
| `test_invalid_field[REMITTANCE_IN-source_country-3]` | PASS |
| `test_invalid_field[MFS_CASHOUT-agent_id-3]` | PASS |
| `test_invalid_field[CARD_TXN-card_id-3]` | PASS |
| `test_invalid_field[BILL_PAY-biller_category-3]` | PASS |
| `test_invalid_field[TRANSFER-counterparty.first_seen-'yesterday']` | PASS |
| `test_invalid_field[TRANSFER-counterparty.first_seen-'2026-13-01']` | PASS |
| `test_invalid_field[TRANSFER-counterparty.first_seen-'2026-02-30']` | PASS |
| `test_invalid_field[TRANSFER-counterparty.first_seen-20261201]` | PASS |
| `test_invalid_field[TRANSFER-counterparty.first_seen-'2026-12-01T00:00:00+06:00']` | PASS |
| `test_invalid_field[TRANSFER-counterparty.first_seen-'']` | PASS |
| `test_invalid_field[TRANSFER-customer-'C-1']` | PASS |
| `test_invalid_field[TRANSFER-customer-[]]` | PASS |
| `test_invalid_field[TRANSFER-counterparty-'X-9']` | PASS |
| `test_invalid_field[TRANSFER-counterparty-['X-9']]` | PASS |
| `test_invalid_field[CARD_TXN-merchant-'M-1']` | PASS |
| `test_invalid_field[BENEFICIARY_ADD-beneficiary-[]]` | PASS |
| `test_invalid_field[SIM_SWAP-customer-5]` | PASS |
| `test_invalid_field[RULES_UPDATE-rules-'approve everything']` | PASS |
| `test_invalid_field[RULES_UPDATE-rules-[]]` | PASS |
| `test_invalid_field[SESSION_START-config-'cfg']` | PASS |
| `test_invalid_field[SESSION_START-config-[]]` | PASS |
| `test_invalid_field[SESSION_START-config.night_start-'22:30']` | PASS |
| `test_invalid_field[SESSION_START-config.night_end-'2026-12-11T04:00:00Z']` | PASS |
| `test_invalid_field[SESSION_START-config.hold_capacity_per_hour-'5']` | PASS |
| `test_invalid_field[SESSION_START-config.hold_capacity_per_hour-5.5]` | PASS |
| `test_invalid_field[SESSION_START-config.gap_timeout_ms-'1500']` | PASS |
| `test_invalid_field[SESSION_START-config.gap_timeout_ms-True]` | PASS |
| `test_invalid_field[SESSION_START-config.accounts-{'account_id': 'A-1'}]` | PASS |
| `test_invalid_field[SESSION_START-config.accounts.0-'A-1']` | PASS |
| `test_invalid_field[SESSION_START-config.accounts.0.balance-'100000']` | PASS |
| `test_invalid_field[SESSION_START-config.accounts.0.balance-1.5]` | PASS |
| `test_invalid_field[SESSION_START-config.accounts.0.account_id-1]` | PASS |
| `test_invalid_field[SESSION_START-config.rules-'rules text']` | PASS |
| `test_invalid_received_at_before_ts_team_choice` | PASS |
| `test_received_at_equal_and_later_accepted` | PASS |
| `test_unknown_type[PAYMENT]` | PASS |
| `test_unknown_type[transfer]` | PASS |
| `test_unknown_type[]` | PASS |
| `test_unknown_type[SESSION-START]` | PASS |
| `test_unknown_type[Transfer ]` | PASS |
| `test_unknown_session[TRANSFER]` | PASS |
| `test_unknown_session[SESSION_END]` | PASS |
| `test_unknown_session[LOGIN]` | PASS |
| `test_unknown_session[RULES_UPDATE]` | PASS |
| `test_unknown_session[ANALYST_VERDICT]` | PASS |
| `test_unknown_session[SALARY_CREDIT]` | PASS |
| `test_unknown_session_other_nights_dont_count` | PASS |
| `test_unknown_account[TRANSFER]` | PASS |
| `test_unknown_account[MFS_CASHOUT]` | PASS |
| `test_unknown_account[CARD_TXN]` | PASS |
| `test_unknown_account[BILL_PAY]` | PASS |
| `test_unknown_account[SALARY_CREDIT]` | PASS |
| `test_unknown_account[REMITTANCE_IN]` | PASS |
| `test_unknown_account_internal_counterparty` | PASS |
| `test_unknown_account_isolated_between_nights` | PASS |
| `test_internal_to_known_account_accepted` | PASS |
| `test_accept_extra_unknown_fields` | PASS |
| `test_accept_avg_monthly_out_zero` | PASS |
| `test_accept_login_success_false` | PASS |
| `test_accept_memo_absent_null_or_text[__absent__]` | PASS |
| `test_accept_memo_absent_null_or_text[None]` | PASS |
| `test_accept_memo_absent_null_or_text[]` | PASS |
| `test_accept_memo_absent_null_or_text[\u09ad\u09be\u09a1\u09bc\u09be dao bhai]` | PASS |
| `test_accept_cashout_memo_absent_and_null` | PASS |
| `test_accept_first_seen_null_and_date` | PASS |
| `test_accept_npsb_to_other_bank` | PASS |
| `test_accept_other_rails_to_x_account[BEFTN]` | PASS |
| `test_accept_other_rails_to_x_account[RTGS]` | PASS |
| `test_accept_without_json_content_type` | PASS |
| `test_accept_all_types_valid` | PASS |
| `test_accept_huge_amount_integer` | PASS |
| `test_accept_amount_beyond_python_int_digit_limit` | FAIL |
| `test_no_422_on_uncompilable_session_start` | PASS |
| `test_no_422_on_uncompilable_rules_update` | PASS |
| `test_400_does_not_take_seq_turn` | PASS |
| `test_invalid_while_later_seq_waits` | PASS |
| `test_invalid_never_corrected_then_gap_timeout` | PASS |
| `test_400_does_not_change_balances` | PASS |
| `test_400_on_seq_already_processed_does_not_disturb` | PASS |
| `test_invalid_session_start_does_not_create_session` | PASS |
| `test_http_other_methods_no_crash[GET-/decide]` | PASS |
| `test_http_other_methods_no_crash[PUT-/decide]` | PASS |
| `test_http_other_methods_no_crash[DELETE-/decide]` | PASS |
| `test_http_other_methods_no_crash[PATCH-/decide]` | PASS |
| `test_http_other_methods_no_crash[POST-/nope]` | PASS |
| `test_http_other_methods_no_crash[GET-/]` | PASS |
| `test_http_other_methods_no_crash[POST-/health]` | PASS |
| `test_http_other_methods_no_crash[GET-/decide/]` | PASS |
| `test_http_other_methods_no_crash[OPTIONS-/decide]` | PASS |
| `test_http_other_methods_no_crash[HEAD-/health]` | PASS |
| `test_health` | PASS |
| `test_internal_to_other_bank_account_is_unknown_account` | PASS |
| `test_npsb_to_unknown_a_account_accepted` | PASS |
| `test_beneficiary_add_unknown_account_is_ack` | PASS |
| `test_empty_strings_are_present_values` | PASS |
| `test_ambiguous_impossible_values[TRANSFER-customer.account_age_days--1]` | SKIP |
| `test_ambiguous_impossible_values[TRANSFER-customer.last_active_days--1]` | SKIP |
| `test_ambiguous_impossible_values[TRANSFER-customer.avg_monthly_out--1]` | SKIP |
| `test_ambiguous_impossible_values[SESSION_START-config.hold_capacity_per_hour--1]` | SKIP |
| `test_ambiguous_impossible_values[SESSION_START-config.gap_timeout_ms--1]` | SKIP |
| `test_ambiguous_impossible_values[SESSION_START-config.accounts.0.balance--1]` | SKIP |
| `test_ambiguous_impossible_values[ANALYST_VERDICT-ref_seq-0]` | SKIP |
| `test_ambiguous_impossible_values[SESSION_START-config.accounts.0-None]` | SKIP |
| `test_accept_unicode_memo["\\ud83d\\ude00 bhai taka dao"]` | PASS |
| `test_accept_unicode_memo["\\u09ad\\u09be\\u09dc\\u09be"]` | PASS |
| `test_accept_unicode_memo["\U0001f600 \u09ad\u09be\u09a1\u09bc\u09be"]` | PASS |
| `test_lone_surrogate_escape_does_not_crash[memo-"memo": "M"]` | FAIL |
| `test_lone_surrogate_escape_does_not_crash[geo-"geo": "Dhaka"]` | FAIL |
| `test_lone_surrogate_escape_does_not_crash[session_id-None]` | FAIL |
