# Audit findings: ledger and bank mechanics (PS §10)

Auditor area: pipeline precedence, HOLD/verdicts, analyst capacity, INTERNAL transfers, FREEZE, confirmed fraud, combined scenarios.
Test file: `tests/audit/test_audit_ledger.py` (37 tests). Every money response is compared field by field (decision, reason_codes,
matched_rules, actions, balance_after; early declines must carry no facts) against an independent reference model
(class `Model` in the test file, written from PS §10 only). Balances are also checked with 1-taka REMITTANCE_IN probes.

Mutation sanity check: a plugin that (a) double-credits INTERNAL receivers on LEGIT and (b) makes capacity off-by-one made
11 of the then-33 tests fail, so the model is sensitive to ledger errors.

**Summary: the main path of PS §10 is correct in every scenario tested.** The only failure is on the internal-error
fallback path (D17), which a normal grader night should not reach.

---

## LED-01: the internal-error fallback answers APPROVE without debiting (and may consume capacity without a HOLD)

- **Severity:** P2 (financial inconsistency, but only after an unexpected exception in the pipeline)
- **Spec reference:** PS §10.1 ("APPROVE on a money-out event debits the amount"), §10.2 step 7, §10.3 ("Only final
  HOLDs use capacity"); design decision D17 ("Money events get the rule **default** decision, with the ledger untouched if the
  error happened before step 7").
- **Scoring dimensions:** decision correctness, balance_after correctness on that event and on every later event of the
  same account (ledger divergence carries forward).
- **Location:** `app/session.py:184` (`stored = Stored(200, _fallback_body(self, ev))`), `app/session.py:194-201`
  (`_fallback_body` always returns `"decision": "APPROVE"`, `reason_codes ["NONE"]`).
- **Scenario A (error before step 7, test fails):** a money-out event; something in steps 4–6 raises (simulated by
  monkeypatching `app.pipeline.evaluate`). Response: `{"decision":"APPROVE","balance_after":100000,...}` for a 500
  transfer from a 100000 balance.
  - Expected (PS §10.1): an APPROVE debits, so balance_after 99500, or a decision that changes nothing (DECLINE).
  - Actual: APPROVE with the ledger untouched. Every later balance of that account is 500 higher than the grader's.
    It also contradicts D17 itself, which says the *rule default* decision, not a hard-coded APPROVE.
- **Scenario B (error after step 7, test passes but shows a smaller inconsistency):** the HOLD was already reserved and
  one unit of capacity consumed when `explain()` raised. The fallback stores APPROVE, so the reservation can never be
  released by a FRAUD verdict (it behaves as a debit, which matches the APPROVE answer), but the hour's capacity has been
  consumed by an event whose final answer was APPROVE (contradicts §10.3 "Only final HOLDs use capacity").
- **Root cause:** `_fallback_body` is a fixed APPROVE body that never consults the ledger state or the ruleset default,
  and `_process` cannot tell whether step 7 already ran.
- **Smallest fix:** in `_fallback_body`, for money-out return `DECLINE` with `["NONE"]` (DECLINE "changes nothing", so it
  is consistent with an untouched ledger), or apply the money effect of whatever decision is returned. Optionally make
  step 7 + response construction atomic: build `explanation` before mutating the ledger (move `explain(...)` above the
  `ledger.debit/reserve` calls in `app/pipeline.py:117-127`) so nothing can raise after the ledger changes.
- **Tests:** `test_fault_injected_error_before_apply_answer_matches_ledger` (FAIL),
  `test_fault_injected_error_after_hold_reserve_keeps_ledger_consistent` (PASS; documents scenario B).

---

## Observations (no defect, no failing test)

- **D10 (default HOLD uses capacity)** agrees with the official text ("The decision is HOLD", PS §10.2 step 5). Tested
  in `test_default_hold_uses_capacity_d10`.
- **D11 (verdict on a never-processed / given-up seq marks no payee)** is consistent with PS §10.4 ("never processed,
  was given up, is still in the future: no money effect") and is the only implementable reading, since the payee is
  unknown. Tested in `test_skipped_seq_verdict_has_no_effect_and_marks_nothing` and the future/never-processed cases of
  `test_verdicts_without_money_effect`.
- A verdict whose `ref_seq` is a *future* seq that is processed later has no effect on that later hold (correct).
- An INTERNAL transfer to the sender's own account is not covered by the spec; not tested.

---

## Test results (`.venv/bin/python -m pytest -q tests/audit/test_audit_ledger.py`, 20:42 BST): 36 passed, 1 failed, 0 skipped

| Test | Result |
|---|---|
| test_frozen_with_insufficient_funds_is_account_frozen | PASS |
| test_frozen_account_receives_salary_remittance_and_internal | PASS |
| test_insufficient_funds_beats_matching_fraud_rule | PASS |
| test_withdraw_exact_plus_minus_one | PASS |
| test_hold_reserves_counts_for_funds_and_credit_follows | PASS |
| test_fraud_releases_once_legit_captures_once_repeats_and_conflicts | PASS |
| test_verdicts_without_money_effect | PASS |
| test_held_card_cashout_billpay_resolved | PASS |
| test_skipped_seq_verdict_has_no_effect_and_marks_nothing | PASS |
| test_capacity_shared_across_customers_and_not_restored | PASS |
| test_capacity_zero_never_holds | PASS |
| test_capacity_across_midnight | PASS |
| test_default_hold_uses_capacity_d10 | PASS |
| test_internal_approved_conserves_money | PASS |
| test_internal_held_legit_twice_credits_once_fraud_releases (scenario D) | PASS |
| test_internal_frozen_receiver_and_frozen_sender | PASS |
| test_internal_circular_burst_out_of_order | PASS |
| test_internal_capacity_exceeded_credits_receiver_now | PASS |
| test_freeze_format_two_rules_one_action_others_unaffected | PASS |
| test_freeze_only_on_final_decline_with_freeze_rule | PASS |
| test_freeze_persists_rules_update_and_verdicts_duplicate_same | PASS |
| test_fraud_verdict_marks_payee_for_any_decision | PASS |
| test_confirmed_fraud_survives_rules_update_no_session_leak | PASS |
| test_scenario_C_capacity_multi_customer_then_midnight | PASS |
| test_scenario_E_fraud_on_approved_then_rules_update_then_other_customer | PASS |
| test_scenario_F_freeze_then_credits_then_outgoing | PASS |
| test_scenario_R_out_of_order_dups_update_funds_capacity_verdicts | PASS |
| test_default_decline_never_freezes_and_stop_blocks_freeze_rule | PASS |
| test_big_integer_balances_exact | PASS |
| test_capacity_bucket_follows_ts_not_seq_order | PASS |
| test_fault_injected_error_after_hold_reserve_keeps_ledger_consistent | PASS |
| test_fault_injected_error_before_apply_answer_matches_ledger | FAIL (LED-01) |
| test_account_balance_fact_is_available_before_event | PASS |
| test_duplicate_of_hold_after_verdict_returns_original_response | PASS |
| test_fraud_on_internal_marks_internal_account_payee | PASS |
| test_hold_with_freeze_flag_capacity_exceeded_no_freeze | PASS |
| test_rejected_400_changes_nothing_then_valid_same_seq | PASS |
