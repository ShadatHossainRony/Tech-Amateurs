# Rule coverage matrix (rule engine, facts, features)

Auditor: rules/facts. Source of truth: RL §1.3-1.6 and §2 keyword table. All tests in `tests/audit/test_audit_rules_facts.py`, run 2026-12-10 ~20:42 BST: **152 passed, 0 failed, 0 skipped**.
Feature meaning column was cross-checked by hand against the official RL §2 wording (all 49 match the implementation's declarative table).

## Features (49)

| Keyword | Official meaning (short) | Tests | Status |
|---|---|---|---|
| `f.agents_90m` | distinct agent_id; MFS_CASHOUT; key account_id; 90 min; +cur; empty 0 | test_feature_window_edges[f.agents_90m], test_feature_no_history[f.agents_90m], test_feature_counts_several_and_distinct, test_feature_current_key_missing_is_null | PASS |
| `f.bills_20m` | count; BILL_PAY; key account_id; 20 min; empty 0 | test_feature_window_edges[f.bills_20m], test_feature_no_history[f.bills_20m] | PASS |
| `f.card_30m` | count; CARD_TXN; key card_id; 30 min; empty 0 | test_feature_window_edges[f.card_30m], test_feature_other_keys_do_not_count, test_feature_current_key_missing_is_null | PASS |
| `f.card_cnt_5m` | count; CARD_TXN; key card_id; 5 min; empty 0 | test_feature_window_edges[f.card_cnt_5m] | PASS |
| `f.card_count_10m` | count; CARD_TXN; key card_id; 10 min; empty 0 | test_feature_window_edges[f.card_count_10m] | PASS |
| `f.card_max_120m` | max amount; CARD_TXN; key card_id; 120 min; +cur; empty missing | test_feature_window_edges[f.card_max_120m], test_feature_no_history[f.card_max_120m], test_received_at_never_changes_facts | PASS |
| `f.card_max_30m` | max amount; CARD_TXN; key card_id; 30 min; empty missing | test_feature_window_edges[f.card_max_30m], test_feature_no_history[f.card_max_30m] | PASS |
| `f.card_txn_15m` | count; CARD_TXN; key card_id; 15 min; empty 0 | test_feature_window_edges[f.card_txn_15m] | PASS |
| `f.cash_count_60m` | count; MFS_CASHOUT; key customer.id; 60 min; empty 0 | test_feature_window_edges[f.cash_count_60m], test_feature_no_history[f.cash_count_60m], test_feature_other_keys_do_not_count | PASS |
| `f.cash_max_45m` | max amount; MFS_CASHOUT; key account_id; 45 min; empty missing | test_feature_window_edges[f.cash_max_45m], test_feature_no_history[f.cash_max_45m], test_feature_counts_several_and_distinct | PASS |
| `f.cashouts_10m` | count; MFS_CASHOUT; key account_id; 10 min; empty 0 | test_feature_window_edges[f.cashouts_10m] | PASS |
| `f.cp_senders_30m` | distinct account_id; TRANSFER; key counterparty.account_id; 30 min; +cur; empty 0 | test_feature_window_edges[f.cp_senders_30m], test_feature_no_history[f.cp_senders_30m], test_feature_current_key_missing_is_null | PASS |
| `f.cust_amt_60m` | sum amount; LOGIN/TRANSFER; key customer.id; 60 min; empty 0 | test_feature_window_edges[f.cust_amt_60m], test_feature_no_history[f.cust_amt_60m], test_feature_counts_several_and_distinct, test_feature_filters | PASS |
| `f.dev_big_60m` | count; MFS_CASHOUT/TRANSFER; key device_id; 60 min; filtered; empty 0 | test_feature_window_edges[f.dev_big_60m], test_feature_filters, test_feature_other_keys_do_not_count, test_feature_current_key_missing_is_null | PASS |
| `f.dev_fail_30m` | count; LOGIN; key device_id; 30 min; filtered; empty 0 | test_feature_window_edges[f.dev_fail_30m], test_feature_filters, test_feature_other_keys_do_not_count, test_feature_current_key_missing_is_null | PASS |
| `f.dev_people_60m` | distinct customer.id; LOGIN/TRANSFER; key device_id; 60 min; empty 0 | test_feature_window_edges[f.dev_people_60m], test_feature_no_history[f.dev_people_60m], test_feature_counts_several_and_distinct, test_feature_filters, test_feature_current_key_missing_is_null | PASS |
| `f.devices_60m` | distinct device_id; LOGIN; key customer.id; 60 min; empty 0 | test_feature_window_edges[f.devices_60m], test_feature_counts_several_and_distinct, test_feature_other_keys_do_not_count, test_feature_current_key_missing_is_null | PASS |
| `f.failed_25m` | count; LOGIN; key customer.id; 25 min; filtered; empty 0 | test_feature_window_edges[f.failed_25m], test_feature_no_history[f.failed_25m], test_feature_filters | PASS |
| `f.failed_logins_20m` | count; LOGIN; key customer.id; 20 min; filtered; empty 0 | test_feature_window_edges[f.failed_logins_20m] | PASS |
| `f.failed_logins_30m` | count; LOGIN; key customer.id; 30 min; filtered; empty 0 | test_feature_window_edges[f.failed_logins_30m], test_feature_counts_several_and_distinct | PASS |
| `f.failed_logins_45m` | count; LOGIN; key customer.id; 45 min; filtered; empty 0 | test_feature_window_edges[f.failed_logins_45m] | PASS |
| `f.failed_logins_60m` | count; LOGIN; key customer.id; 60 min; filtered; empty 0 | test_feature_window_edges[f.failed_logins_60m], test_duplicate_with_other_received_at_counts_once, test_feature_other_keys_do_not_count, test_history_includes_declined_and_nonmoney_excludes_invalid_and_duplicate, test_given_up_event_not_in_history | PASS |
| `f.last_memo` | latest memo; TRANSFER; key account_id; empty missing | test_feature_no_history[f.last_memo], test_last_memo_empty_and_null, test_feature_latest_value_features, test_feature_other_keys_do_not_count | PASS |
| `f.last_out_memo` | latest memo; MFS_CASHOUT/TRANSFER; key account_id; empty missing | test_feature_no_history[f.last_out_memo], test_feature_latest_value_features, test_last_memo_empty_and_null | PASS |
| `f.last_reset_method` | latest method; PASSWORD_RESET; key customer.id; empty missing | test_feature_no_history[f.last_reset_method], test_feature_latest_value_features | PASS |
| `f.mins_since_device_change` | mins_since; DEVICE_CHANGE; key customer.id; empty missing | test_feature_no_history[f.mins_since_device_change], test_feature_mins_since_rounded_down | PASS |
| `f.mins_since_fail` | mins_since; LOGIN; key customer.id; filtered; empty missing | test_feature_no_history[f.mins_since_fail], test_feature_mins_since_rounded_down, test_feature_mins_since_uses_latest | PASS |
| `f.mins_since_login` | mins_since; LOGIN; key customer.id; filtered; empty missing | test_feature_no_history[f.mins_since_login], test_feature_mins_since_rounded_down, test_feature_mins_since_uses_latest | PASS |
| `f.mins_since_out` | mins_since; BILL_PAY/CARD_TXN/MFS_CASHOUT/TRANSFER; key account_id; empty missing | test_feature_no_history[f.mins_since_out], test_feature_mins_since_rounded_down, test_feature_mins_since_uses_latest, test_feature_other_keys_do_not_count, test_received_at_never_changes_facts | PASS |
| `f.mins_since_reset` | mins_since; PASSWORD_RESET; key customer.id; empty missing | test_feature_no_history[f.mins_since_reset], test_feature_mins_since_rounded_down | PASS |
| `f.mins_since_sim_swap` | mins_since; SIM_SWAP; key customer.id; empty missing | test_feature_no_history[f.mins_since_sim_swap], test_feature_mins_since_rounded_down, test_feature_mins_since_uses_latest, test_feature_other_keys_do_not_count, test_rules_update_facts_follow_and_history_before_update | PASS |
| `f.new_device` | latest new_device_id; DEVICE_CHANGE; key customer.id; empty missing | test_feature_no_history[f.new_device], test_feature_latest_value_features, test_feature_other_keys_do_not_count | PASS |
| `f.out_cnt_60m` | count; BILL_PAY/CARD_TXN/MFS_CASHOUT/TRANSFER; key account_id; 60 min; empty 0 | test_feature_window_edges[f.out_cnt_60m] | PASS |
| `f.out_count_10m` | count; BILL_PAY/CARD_TXN/MFS_CASHOUT/TRANSFER; key account_id; 10 min; empty 0 | test_feature_window_edges[f.out_count_10m], test_feature_no_history[f.out_count_10m], test_received_at_never_changes_facts, test_hold_capacity_keeps_matched_rules_and_facts | PASS |
| `f.out_count_15m` | count; BILL_PAY/CARD_TXN/MFS_CASHOUT/TRANSFER; key account_id; 15 min; empty 0 | test_feature_window_edges[f.out_count_15m], test_facts_short_circuit_undefined_and_event_fields | PASS |
| `f.out_count_20m` | count; BILL_PAY/CARD_TXN/MFS_CASHOUT/TRANSFER; key account_id; 20 min; empty 0 | test_feature_window_edges[f.out_count_20m] | PASS |
| `f.out_count_25m` | count; BILL_PAY/CARD_TXN/MFS_CASHOUT/TRANSFER; key account_id; 25 min; empty 0 | test_feature_window_edges[f.out_count_25m] | PASS |
| `f.out_count_30m` | count; BILL_PAY/CARD_TXN/MFS_CASHOUT/TRANSFER; key account_id; 30 min; empty 0 | test_feature_window_edges[f.out_count_30m], test_feature_other_keys_do_not_count, test_feature_counts_several_and_distinct, test_history_includes_declined_and_nonmoney_excludes_invalid_and_duplicate, test_rules_update_facts_follow_and_history_before_update | PASS |
| `f.out_new_sum_90m` | sum amount; TRANSFER; key account_id; 90 min; filtered; empty 0 | test_feature_window_edges[f.out_new_sum_90m], test_feature_no_history[f.out_new_sum_90m], test_feature_filters | PASS |
| `f.out_sum_15m` | sum amount; BILL_PAY/CARD_TXN/MFS_CASHOUT/TRANSFER; key account_id; 15 min; empty 0 | test_feature_window_edges[f.out_sum_15m], test_received_at_never_changes_facts | PASS |
| `f.out_sum_30m` | sum amount; BILL_PAY/CARD_TXN/MFS_CASHOUT/TRANSFER; key account_id; 30 min; empty 0 | test_feature_window_edges[f.out_sum_30m], test_feature_counts_several_and_distinct, test_history_includes_declined_and_nonmoney_excludes_invalid_and_duplicate | PASS |
| `f.out_sum_30m_inc` | sum amount; BILL_PAY/CARD_TXN/MFS_CASHOUT/TRANSFER; key account_id; 30 min; +cur; empty 0 | test_feature_window_edges[f.out_sum_30m_inc], test_feature_no_history[f.out_sum_30m_inc], test_feature_counts_several_and_distinct, test_big_integer_sums_exact | PASS |
| `f.out_sum_60m` | sum amount; BILL_PAY/CARD_TXN/MFS_CASHOUT/TRANSFER; key account_id; 60 min; empty 0 | test_feature_window_edges[f.out_sum_60m], test_feature_other_keys_do_not_count | PASS |
| `f.out_sum_90m` | sum amount; BILL_PAY/CARD_TXN/MFS_CASHOUT/TRANSFER; key account_id; 90 min; empty 0 | test_feature_window_edges[f.out_sum_90m] | PASS |
| `f.payers_60m` | distinct account_id; TRANSFER; key counterparty.account_id; 60 min; empty 0 | test_feature_window_edges[f.payers_60m], test_feature_no_history[f.payers_60m], test_feature_other_keys_do_not_count, test_feature_current_key_missing_is_null | PASS |
| `f.senders_15m` | distinct account_id; TRANSFER; key counterparty.account_id; 15 min; +cur; empty 0 | test_feature_window_edges[f.senders_15m], test_feature_no_history[f.senders_15m], test_feature_current_key_missing_is_null | PASS |
| `f.senders_to_cp_60m` | distinct account_id; TRANSFER; key counterparty.account_id; 60 min; +cur; empty 0 | test_feature_window_edges[f.senders_to_cp_60m], test_feature_no_history[f.senders_to_cp_60m], test_feature_current_key_missing_is_null | PASS |
| `f.small_card_10m` | count; CARD_TXN; key card_id; 10 min; filtered; empty 0 | test_feature_window_edges[f.small_card_10m], test_feature_filters, test_feature_counts_several_and_distinct | PASS |
| `f.tr_max_60m` | max amount; TRANSFER; key account_id; 60 min; empty missing | test_feature_window_edges[f.tr_max_60m], test_feature_no_history[f.tr_max_60m], test_feature_other_keys_do_not_count, test_big_integer_sums_exact | PASS |

## Built-in facts (8)

| Keyword | Official meaning | Tests | Status |
|---|---|---|---|
| `account.balance` | available balance of account_id just before the event (after holds) | test_account_balance_is_available_before_event, test_balance_internal_credit_and_held_internal, test_facts_short_circuit_undefined_and_event_fields | PASS |
| `txn.hour` | Dhaka clock hour 0-23 of ts | test_txn_hour_across_midnight, test_disabled_rule_skipped_and_facts_not_reported, test_rules_update_facts_follow_and_history_before_update | PASS |
| `txn.geo_is_home` | geo == customer.home_geo; missing without geo (CARD_TXN, BILL_PAY) | test_geo_is_home_and_pct, test_feature_current_key_missing_is_null | PASS |
| `txn.amount_pct_of_monthly_avg` | floor(amount*100/max(1,avg_monthly_out)) | test_geo_is_home_and_pct | PASS |
| `counterparty.is_new` | first_seen is null; TRANSFER only | test_first_seen_days_dhaka_calendar, test_feature_current_key_missing_is_null, test_ato02_grouping_16 | PASS |
| `counterparty.first_seen_days` | Dhaka calendar days since first_seen; missing if null; TRANSFER only | test_first_seen_days_dhaka_calendar, test_feature_current_key_missing_is_null | PASS |
| `counterparty.confirmed_fraud` | payee marked by an earlier FRAUD verdict on a transfer; TRANSFER only | test_confirmed_fraud, test_confirmed_fraud_whatever_decision_and_only_transfers, test_feature_current_key_missing_is_null | PASS |
| `counterparty.mins_since_beneficiary_add` | whole minutes since this customer last added this payee; missing if never | test_mins_since_beneficiary_add_latest_same_customer, test_feature_mins_since_rounded_down, test_feature_current_key_missing_is_null | PASS |

## Event fields (36)

Dotted-path read of the current event; absent/null -> missing (fields of non-money types are missing on money-out events: is_missing matches); strict type (string form of a number never matches); never reported in `facts` (checked in test_facts_short_circuit_undefined_and_event_fields).

| Keyword | Tests | Status |
|---|---|---|
| `event.type` | test_event_fields[event.type], every reader rule (eq NEVER), test_feature_window_edges | PASS |
| `event.amount` | test_event_fields[event.amount], test_ato02_grouping_16, test_account_balance_is_available_before_event, test_priority_ascending_and_stop_only_when_matching | PASS |
| `event.account_id` | test_event_fields[event.account_id] | PASS |
| `event.customer.id` | test_event_fields[event.customer.id] | PASS |
| `event.customer.segment` | test_event_fields[event.customer.segment] | PASS |
| `event.customer.age_band` | test_event_fields[event.customer.age_band] | PASS |
| `event.customer.account_age_days` | test_event_fields[event.customer.account_age_days] | PASS |
| `event.customer.last_active_days` | test_event_fields[event.customer.last_active_days] | PASS |
| `event.customer.avg_monthly_out` | test_event_fields[event.customer.avg_monthly_out] | PASS |
| `event.customer.home_geo` | test_event_fields[event.customer.home_geo] | PASS |
| `event.geo` | test_event_fields[event.geo] | PASS |
| `event.device_id` | test_event_fields[event.device_id] | PASS |
| `event.rail` | test_event_fields[event.rail] | PASS |
| `event.memo` | test_event_fields[event.memo] | PASS |
| `event.counterparty.account_id` | test_event_fields[event.counterparty.account_id] | PASS |
| `event.counterparty.bank` | test_event_fields[event.counterparty.bank] | PASS |
| `event.counterparty.name` | test_event_fields[event.counterparty.name] | PASS |
| `event.counterparty.first_seen` | test_event_fields[event.counterparty.first_seen] | PASS |
| `event.agent_id` | test_event_fields[event.agent_id] | PASS |
| `event.card_id` | test_event_fields[event.card_id] | PASS |
| `event.merchant.id` | test_event_fields[event.merchant.id] | PASS |
| `event.merchant.category` | test_event_fields[event.merchant.category], test_undefined_names_read_missing_end_to_end (missing on TRANSFER, not_in false) | PASS |
| `event.merchant.country` | test_event_fields[event.merchant.country] | PASS |
| `event.entry_mode` | test_event_fields[event.entry_mode] | PASS |
| `event.biller_category` | test_event_fields[event.biller_category] | PASS |
| `event.source` | test_event_fields[event.source] | PASS |
| `event.source_country` | test_event_fields[event.source_country] | PASS |
| `event.success` | test_event_fields[event.success] | PASS |
| `event.old_device_id` | test_event_fields[event.old_device_id] | PASS |
| `event.new_device_id` | test_event_fields[event.new_device_id] | PASS |
| `event.method` | test_event_fields[event.method] | PASS |
| `event.beneficiary.account_id` | test_event_fields[event.beneficiary.account_id] | PASS |
| `event.beneficiary.bank` | test_event_fields[event.beneficiary.bank] | PASS |
| `event.beneficiary.name` | test_event_fields[event.beneficiary.name] | PASS |
| `event.ref_seq` | test_event_fields[event.ref_seq] | PASS |
| `event.verdict` | test_event_fields[event.verdict] | PASS |

## Operators, outcome words and ruleset semantics

| Item | Official meaning | Tests | Status |
|---|---|---|---|
| `eq` | same JSON type and equal; strings exact | test_operators_strict_types_and_missing, test_ato02_grouping_16 | PASS |
| `neq` | same type and not equal; missing -> false | test_operators_strict_types_and_missing, test_undefined_names_read_missing_end_to_end | PASS |
| `gt/gte/lt/lte` | numeric, fact must be a number; big ints | test_operators_strict_types_and_missing, test_ato02_grouping_16 | PASS |
| `in` | equals one element (strict types); [] false | test_operators_strict_types_and_missing | PASS |
| `not_in` | equals none; [] true; missing -> false | test_operators_strict_types_and_missing, test_undefined_names_read_missing_end_to_end | PASS |
| `contains_any` | NFC + lower both sides, substring; [] false; '' matches any present string | test_contains_any_nfc_lower_bangla_empty | PASS |
| `is_missing` | missing or null | test_operators_strict_types_and_missing | PASS |
| `all` | every child; empty true | test_operators_strict_types_and_missing, test_ato02_grouping_16 | PASS |
| `any` | some child; empty false | test_operators_strict_types_and_missing, test_ato02_grouping_16 | PASS |
| `not` | child false (missing leaf -> not -> true) | test_operators_strict_types_and_missing, test_undefined_names_read_missing_end_to_end | PASS |
| `APPROVE/HOLD/DECLINE` | most severe of matched wins (D2) | test_most_severe_wins_reasons_ordered_dedup, test_priority_tie_broken_by_codepoint_id | PASS |
| `default` | decision+reason when nothing matched | test_default_when_nothing_matches, test_matched_approve_none_reason | PASS |
| `reasons (5 families + NONE)` | matched reasons in eval order, dedup, NONE dropped (D3) | test_most_severe_wins_reasons_ordered_dedup, test_priority_tie_broken_by_codepoint_id | PASS |
| `freeze` | only when final DECLINE and a matched DECLINE rule freezes | test_frozen_step_has_no_facts, test_priority_ascending_and_stop_only_when_matching | PASS |
| `stop` | only a matching stop rule halts; facts of later rules still reported | test_priority_ascending_and_stop_only_when_matching, test_priority_tie_broken_by_codepoint_id | PASS |
| `priority / id tie` | ascending priority, then id code-point order (R-10 < R-9) | test_priority_tie_broken_by_codepoint_id | PASS |
| `enabled:false` | skipped; facts not reported | test_disabled_rule_skipped_and_facts_not_reported | PASS |
| `matched_rules` | ids in evaluation order | test_most_severe_wins_reasons_ordered_dedup, test_hold_capacity_keeps_matched_rules_and_facts | PASS |
| `facts reporting` | all built-ins/features read by enabled rules, null when missing, no event.*, undefined left out, {} at frozen/funds step | test_facts_short_circuit_undefined_and_event_fields, test_frozen_step_has_no_facts, test_history_includes_declined_and_nonmoney_excludes_invalid_and_duplicate | PASS |
| `RULES_UPDATE` | facts follow new rules; features see history before update (Scenario K) | test_rules_update_facts_follow_and_history_before_update | PASS |
| `three clocks` | received_at never changes facts; windows use ts | test_received_at_never_changes_facts | PASS |

Reason families ACCOUNT_TAKEOVER, MULE_ACTIVITY, SOCIAL_ENGINEERING_SCAM, CARD_TESTING, DORMANT_REACTIVATION and NONE all appear in at least one passing end-to-end test above.
