# Audit findings: rule engine, facts and features

Auditor: rules/facts (RL §1.2-1.6, §2; PS §8.2, §10). Time-boxed run, 2026-12-10 20:36-20:50 BST.
Test file: `tests/audit/test_audit_rules_facts.py`. Command:
`.venv/bin/python -m pytest -q tests/audit/test_audit_rules_facts.py` -> **152 passed, 0 failed, 0 skipped** (2.5 s).
Coverage per keyword: `audit/RULE_COVERAGE_MATRIX.md`.

Expected values were derived by hand from the official RL §2 keyword table and §1.3-1.6 text, not from app code.
Nearly every test runs end to end through `/decide` with a reader rule that never matches, so all the facts it reads get reported.

## Summary

**No confirmed bugs in this area.** All of the following agree with the official text:

* all 49 features: window edges at exactly W×60 s (counts) and W×60+1 s (does not), +cur on the six +cur
  features only, no history, several events, other accounts/customers/cards/devices/payees not counted,
  missing current key -> null, filters (first_seen null, amount >= 10000, amount <= 100, success true/false),
  logins skipped in `f.cust_amt_60m`, cash-outs never counted in `f.dev_big_60m`, latest-value features return
  missing when the latest event lacks the field (and do not fall back to an older one), "minutes since" floors;
* all 8 built-ins: `txn.hour` across midnight, `first_seen_days` uses the Dhaka calendar date (00:30 Dhaka = previous UTC day),
  `geo_is_home` is missing on CARD_TXN, pct with avg 0 uses max(1, avg), `account.balance` after a hold reserve, an
  approved INTERNAL credit and a LEGIT capture, `confirmed_fraud` set even when the referenced transfer was declined
  (LEGIT sets nothing), `mins_since_beneficiary_add` uses the latest add by the same customer;
* all 36 event fields resolve (eq on the real value matches; the string form of a number or another type never matches; fields of non-money types read as missing on money-out events); they are never reported;
* operators: strict types, missing/null -> false for neq/not_in and `not` flips it, empty in/not_in/all/any,
  2^63-sized integers, contains_any with NFC (decomposed vs composed), lower-casing, Bangla, and the empty-string element;
* all 16 combinations of R-ATO-02 `A AND B AND (C OR D)`;
* ruleset semantics: ascending priority, id ties in code-point order (`R-10` before `R-9`), a stop rule that does not match has no effect,
  a matching stop halts evaluation but the facts of later rules are still reported, disabled rules are skipped and their facts not reported, the default applies when nothing matches,
  most severe decision wins, reasons in evaluation order with duplicates removed and NONE dropped, matched_rules in evaluation order, hold capacity keeps matched_rules and facts;
* facts reporting: facts in short-circuited branches are reported, event.* never, undefined names (`f.risk_score`,
  `f.out_count_45m`, `UNDEFINED:x`) left out, `{}` at the frozen and funds steps;
* history includes declined and non-money events; it excludes invalid events, duplicates and given-up seqs; RULES_UPDATE
  switches the reported facts, and features count events from before the update (Scenario K);
* changing received_at changes no fact; a duplicate with another received_at counts once; sums and maxima of amounts above 2^60 stay exact; an empty-string memo is reported as "" and a null memo as null.

## Decisions review (D2, D3, D12)

* **D2** (most severe wins): official text is silent (gap acknowledged in SPEC §7.1); does not contradict RL/PS.
* **D3** (reasons of all matched rules, evaluation order, dedup, NONE dropped): consistent with PS §8 "From the
  matched rules ... Order matters. ["NONE"] when there is nothing to report". Alternative readings remain possible
  (switch `NW_REASON_POLICY`); not contradicted.
* **D12** (undefined names left out of facts): matches PS §8.2 verbatim ("echo them as null or leave them out").

## Observations (P3, no failing test, no action required for the deadline)

### RUL-01: `mins_since_beneficiary_add` compares ids with loose `==` (P3)
* Spec: RL §1.6 item 3 / §2 (same customer, same payee; values of different types differ).
* Scoring dimension: facts / decision (theoretical only).
* File: `app/facts.py:84-85`.
* Scenario: a customer id or payee id that is the integer 5 in one event and the string "5" in another.
* Expected: the two never match. Actual: Python `==` would still keep type separation for str vs int, but `1 == True` would match.
  Unreachable today, because validation (`app/validation.py` TYPE_FIELDS) forces these fields to be strings.
* Root cause: unlike `app/features.py` (`_same`), this built-in compares without the strict-type helper.
* Smallest fix: use `features._same(...)` for both comparisons. Test: none (unreachable through the API).

### RUL-02: features with no window do not bound history to `h.ts <= t` (P3)
* Spec: PS §7 "ts ... strictly increasing with seq"; RL §1.6 item 4.
* File: `app/features.py:129` (the `ts <= t` bound applies only when there is a window); `app/facts.py:83`.
* Scenario: an earlier seq with a later ts, which PS §7 says never happens. `f.mins_since_*` would then be negative.
  `app/validation.py:179` does not enforce ts monotonicity, so the code relies entirely on the grader's guarantee.
* Expected / actual: n/a under the official guarantee. Smallest fix (optional): skip `h["_t"] > t` for every agg.
  Test: none (the official contract excludes it).

## Test results

| Test | Result |
|---|---|
| test_feature_window_edges[f.bills_20m] | PASS |
| test_feature_window_edges[f.card_30m] | PASS |
| test_feature_window_edges[f.card_cnt_5m] | PASS |
| test_feature_window_edges[f.card_count_10m] | PASS |
| test_feature_window_edges[f.card_max_120m] | PASS |
| test_feature_window_edges[f.card_max_30m] | PASS |
| test_feature_window_edges[f.card_txn_15m] | PASS |
| test_feature_window_edges[f.cash_count_60m] | PASS |
| test_feature_window_edges[f.cash_max_45m] | PASS |
| test_feature_window_edges[f.cashouts_10m] | PASS |
| test_feature_window_edges[f.cp_senders_30m] | PASS |
| test_feature_window_edges[f.cust_amt_60m] | PASS |
| test_feature_window_edges[f.dev_big_60m] | PASS |
| test_feature_window_edges[f.dev_fail_30m] | PASS |
| test_feature_window_edges[f.dev_people_60m] | PASS |
| test_feature_window_edges[f.devices_60m] | PASS |
| test_feature_window_edges[f.failed_25m] | PASS |
| test_feature_window_edges[f.failed_logins_20m] | PASS |
| test_feature_window_edges[f.failed_logins_30m] | PASS |
| test_feature_window_edges[f.failed_logins_45m] | PASS |
| test_feature_window_edges[f.failed_logins_60m] | PASS |
| test_feature_window_edges[f.out_cnt_60m] | PASS |
| test_feature_window_edges[f.out_count_10m] | PASS |
| test_feature_window_edges[f.out_count_15m] | PASS |
| test_feature_window_edges[f.out_count_20m] | PASS |
| test_feature_window_edges[f.out_count_25m] | PASS |
| test_feature_window_edges[f.out_count_30m] | PASS |
| test_feature_window_edges[f.out_new_sum_90m] | PASS |
| test_feature_window_edges[f.out_sum_30m_inc] | PASS |
| test_feature_window_edges[f.out_sum_15m] | PASS |
| test_feature_window_edges[f.out_sum_30m] | PASS |
| test_feature_window_edges[f.out_sum_60m] | PASS |
| test_feature_window_edges[f.out_sum_90m] | PASS |
| test_feature_window_edges[f.payers_60m] | PASS |
| test_feature_window_edges[f.senders_15m] | PASS |
| test_feature_window_edges[f.senders_to_cp_60m] | PASS |
| test_feature_window_edges[f.small_card_10m] | PASS |
| test_feature_window_edges[f.tr_max_60m] | PASS |
| test_feature_window_edges[f.agents_90m] | PASS |
| test_feature_no_history[f.agents_90m] | PASS |
| test_feature_no_history[f.bills_20m] | PASS |
| test_feature_no_history[f.card_max_120m] | PASS |
| test_feature_no_history[f.card_max_30m] | PASS |
| test_feature_no_history[f.cash_count_60m] | PASS |
| test_feature_no_history[f.cash_max_45m] | PASS |
| test_feature_no_history[f.cp_senders_30m] | PASS |
| test_feature_no_history[f.cust_amt_60m] | PASS |
| test_feature_no_history[f.dev_people_60m] | PASS |
| test_feature_no_history[f.failed_25m] | PASS |
| test_feature_no_history[f.last_memo] | PASS |
| test_feature_no_history[f.last_out_memo] | PASS |
| test_feature_no_history[f.last_reset_method] | PASS |
| test_feature_no_history[f.mins_since_device_change] | PASS |
| test_feature_no_history[f.mins_since_fail] | PASS |
| test_feature_no_history[f.mins_since_login] | PASS |
| test_feature_no_history[f.mins_since_out] | PASS |
| test_feature_no_history[f.mins_since_reset] | PASS |
| test_feature_no_history[f.mins_since_sim_swap] | PASS |
| test_feature_no_history[f.new_device] | PASS |
| test_feature_no_history[f.out_count_10m] | PASS |
| test_feature_no_history[f.out_new_sum_90m] | PASS |
| test_feature_no_history[f.out_sum_30m_inc] | PASS |
| test_feature_no_history[f.payers_60m] | PASS |
| test_feature_no_history[f.senders_15m] | PASS |
| test_feature_no_history[f.senders_to_cp_60m] | PASS |
| test_feature_no_history[f.tr_max_60m] | PASS |
| test_feature_other_keys_do_not_count | PASS |
| test_feature_counts_several_and_distinct | PASS |
| test_feature_mins_since_rounded_down | PASS |
| test_feature_mins_since_uses_latest | PASS |
| test_feature_latest_value_features | PASS |
| test_feature_current_key_missing_is_null | PASS |
| test_history_includes_declined_and_nonmoney_excludes_invalid_and_duplicate | PASS |
| test_txn_hour_across_midnight | PASS |
| test_first_seen_days_dhaka_calendar | PASS |
| test_geo_is_home_and_pct | PASS |
| test_account_balance_is_available_before_event | PASS |
| test_confirmed_fraud | PASS |
| test_mins_since_beneficiary_add_latest_same_customer | PASS |
| test_operators_strict_types_and_missing | PASS |
| test_contains_any_nfc_lower_bangla_empty | PASS |
| test_ato02_grouping_16[True-True-True-True] | PASS |
| test_ato02_grouping_16[True-True-True-False] | PASS |
| test_ato02_grouping_16[True-True-False-True] | PASS |
| test_ato02_grouping_16[True-True-False-False] | PASS |
| test_ato02_grouping_16[True-False-True-True] | PASS |
| test_ato02_grouping_16[True-False-True-False] | PASS |
| test_ato02_grouping_16[True-False-False-True] | PASS |
| test_ato02_grouping_16[True-False-False-False] | PASS |
| test_ato02_grouping_16[False-True-True-True] | PASS |
| test_ato02_grouping_16[False-True-True-False] | PASS |
| test_ato02_grouping_16[False-True-False-True] | PASS |
| test_ato02_grouping_16[False-True-False-False] | PASS |
| test_ato02_grouping_16[False-False-True-True] | PASS |
| test_ato02_grouping_16[False-False-True-False] | PASS |
| test_ato02_grouping_16[False-False-False-True] | PASS |
| test_ato02_grouping_16[False-False-False-False] | PASS |
| test_priority_tie_broken_by_codepoint_id | PASS |
| test_priority_ascending_and_stop_only_when_matching | PASS |
| test_most_severe_wins_reasons_ordered_dedup | PASS |
| test_default_when_nothing_matches | PASS |
| test_disabled_rule_skipped_and_facts_not_reported | PASS |
| test_facts_short_circuit_undefined_and_event_fields | PASS |
| test_frozen_step_has_no_facts | PASS |
| test_rules_update_facts_follow_and_history_before_update | PASS |
| test_received_at_never_changes_facts | PASS |
| test_feature_filters | PASS |
| test_given_up_event_not_in_history | PASS |
| test_balance_internal_credit_and_held_internal | PASS |
| test_confirmed_fraud_whatever_decision_and_only_transfers | PASS |
| test_hold_capacity_keeps_matched_rules_and_facts | PASS |
| test_undefined_names_read_missing_end_to_end | PASS |
| test_event_fields[event.type] | PASS |
| test_event_fields[event.amount] | PASS |
| test_event_fields[event.account_id] | PASS |
| test_event_fields[event.customer.id] | PASS |
| test_event_fields[event.customer.segment] | PASS |
| test_event_fields[event.customer.age_band] | PASS |
| test_event_fields[event.customer.account_age_days] | PASS |
| test_event_fields[event.customer.last_active_days] | PASS |
| test_event_fields[event.customer.avg_monthly_out] | PASS |
| test_event_fields[event.customer.home_geo] | PASS |
| test_event_fields[event.geo] | PASS |
| test_event_fields[event.device_id] | PASS |
| test_event_fields[event.rail] | PASS |
| test_event_fields[event.memo] | PASS |
| test_event_fields[event.counterparty.account_id] | PASS |
| test_event_fields[event.counterparty.bank] | PASS |
| test_event_fields[event.counterparty.name] | PASS |
| test_event_fields[event.counterparty.first_seen] | PASS |
| test_event_fields[event.agent_id] | PASS |
| test_event_fields[event.card_id] | PASS |
| test_event_fields[event.merchant.id] | PASS |
| test_event_fields[event.merchant.category] | PASS |
| test_event_fields[event.merchant.country] | PASS |
| test_event_fields[event.entry_mode] | PASS |
| test_event_fields[event.biller_category] | PASS |
| test_event_fields[event.source] | PASS |
| test_event_fields[event.source_country] | PASS |
| test_event_fields[event.success] | PASS |
| test_event_fields[event.old_device_id] | PASS |
| test_event_fields[event.new_device_id] | PASS |
| test_event_fields[event.method] | PASS |
| test_event_fields[event.beneficiary.account_id] | PASS |
| test_event_fields[event.beneficiary.bank] | PASS |
| test_event_fields[event.beneficiary.name] | PASS |
| test_event_fields[event.ref_seq] | PASS |
| test_event_fields[event.verdict] | PASS |
| test_last_memo_empty_and_null | PASS |
| test_big_integer_sums_exact | PASS |
| test_duplicate_with_other_received_at_counts_once | PASS |
| test_matched_approve_none_reason | PASS |
