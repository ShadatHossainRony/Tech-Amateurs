# Compiler audit (fault injection + live wording)

Auditor: compiler. Time: 2026-12-10 20:36–20:45 BST. Scope: `app/rules/compiler.py` (RuleCompiler, RulesetHandle, voting),
with `schema.py` and `guards.py` as used by it. No files under app/, docs/, tests/unit, tests/fixtures or config were changed.

Files:
- `tests/audit/test_audit_compiler_faults.py`: 49 no-network tests, voting ON (`NW_COMPILE_VOTES=2`). **44 pass, 5 fail (all findings).**
- `tests/audit/live_wording.py`: 45 new rule texts against the real `gpt-5.4-mini` (low effort), production voting.
  Run: `.venv/bin/python tests/audit/live_wording.py` (all) or `... live_wording.py w29` (ids >= w29).

---

## CMP-01: a transient compile failure disables the rule for the whole ruleset (the handle never retries)
- **Severity:** P1
- **Spec:** design decision D5 (compile in the background), D9 (a rule that fails to compile is treated as never matching). D9 is
  meant for texts that *cannot* be compiled. Here a passing glitch (a 429 burst, a 5xx, a timeout) has the same permanent effect.
- **Scoring dimensions:** decision accuracy (every money event after the RULES_UPDATE is judged without that rule), reasons/freeze/stop.
- **Where:** `app/rules/compiler.py:426` (`RulesetHandle.__init__` takes one future per text, once);
  `app/rules/compiler.py:446` (`_snapshot` reports a failed future as failed forever); `app/rules/compiler.py:195` (in the
  backoff window `_task_for` hands out an already-failed future); `app/session.py:89` (`set_ruleset` builds ONE handle per
  RULES_UPDATE) + `app/session.py:117` (`prefetch` compiles first, with a throw-away handle); `app/pipeline.py:87` calls
  `get()` on that same handle for every event.
- **Scenario:** a RULES_UPDATE arrives while the OpenAI org is rate-limited. In the live run this really happened: 2 of 17
  texts failed outright with `429 ... Please try again in 235ms` (w34, w39), and both compiled correctly 5/5 a moment later.
  (a) The handle's future failed → `get()` returns `complete: false, failed: [id]` for the rest of the ruleset, although the
  20 s backoff expired long ago. (b) If the prefetch compile failed < 20 s before the RULES_UPDATE's turn, `set_ruleset` gets
  the backoff's failed future at once, without a single LLM call.
- **Expected:** after the backoff, a later `get()` on the same handle retries (the brief: "later calls return more").
- **Actual:** the rule stays failed until the next RULES_UPDATE (possibly the whole night) and is treated as never matching.
- **Root cause:** `RulesetHandle` stores the futures from construction and never asks `_task_for` again.
- **Smallest fix:** in `RulesetHandle.get()`, before waiting, replace each future that is done with an exception:
  `if f.done() and not f.cancelled() and f.exception() is not None: self._futures[t] = self._compiler._task_for(t)`.
  `_task_for` already applies the backoff (no storm), and after the backoff it starts one shared retry. Optionally make the
  backoff shorter for transient errors (429/5xx/timeout) than for real compile failures.
- **Tests:** `test_handle_recovers_after_transient_failure`, `test_prefetch_failure_poisons_the_live_handle` (both FAIL).

## CMP-02: no backoff between attempts on 429/5xx; a 235 ms rate-limit fails the whole text and starts the 20 s backoff
- **Severity:** P2 (it is what turns into CMP-01 in practice)
- **Spec:** D13 (model gpt-5.4-mini, low effort), D22 (voting).
- **Scoring dimensions:** decision accuracy under load; LLM cost.
- **Where:** `app/rules/compiler.py:345` (network/API errors → `continue` straight away, with no delay and no `Retry-After`);
  `app/rules/compiler.py:299` (votes 1 and 2 fire at the same moment, then vote 3); `app/rules/compiler.py:235` (`max_retries=1`).
- **Scenario:** org TPM is saturated (live: `Limit 2000000, Used 2000000 ... try again in 235ms`). Each failing text costs
  3 votes x 2 attempts = 6 completions (up to 12 HTTP requests with the SDK retry) in about 3 s, and then fails.
  Live batch 2: 76 log lines with 429s, 2 texts failed, and 5 more texts survived with only ONE vote (`votes=1/1`: w29, w30, w31, w33, w40),
  so voting silently drops to a single compile exactly when the API is in trouble.
- **Expected:** a transient error waits briefly (honouring "try again in Xms", for example 0.3 to 1 s with jitter) inside the
  compile budget before the next attempt; the third vote is not sent if both first failures were 429s.
- **Actual:** an immediate retry, which adds to the load, and then a hard failure.
- **Smallest fix:** in `_compile_llm_once`, on an exception whose `status_code` is in (429, 500, 502, 503) or that is a
  timeout or connection error, `await asyncio.sleep(min(2.0, 0.4 * n + random.random() * 0.3))` before `continue`; or
  create the client with `max_retries=3`.
- **Test:** `test_calls_per_failed_text_under_persistent_429` (PASS, it pins 6 calls); live log in the section below.

## CMP-03: no-majority (1/2) and single-vote (1/1) compiles are written to the JSONL cache permanently
- **Severity:** P2
- **Spec:** D22 (a mistranslation must happen twice, the same way, to get through); the brief: "the JSONL cache is written only for clean results".
- **Scoring dimensions:** decision accuracy across restarts and replays.
- **Where:** `app/rules/compiler.py:223` (`if self.use_stores and not res.problems: self._persist(...)`) together with
  `app/rules/compiler.py:319` (when `agree < 2` it only logs).
- **Scenario:** votes 1 and 2 are both guard-clean but mean different things (`gte` vs `gt`), and the tie-break vote hits a
  429. `max()` then picks the first group, a coin flip. Or votes 2 and 3 both fail, so one unvalidated opinion wins (1/1).
- **Expected:** that result is used for this process at most; it is not persisted, so a restart recompiles it with full voting.
- **Actual:** it is persisted to the JSONL cache. The cache is loaded before the LLM on every start (`compiler.py:211-215`),
  so the coin flip becomes permanent and voting never runs again for that text.
- **Smallest fix:** let `_compile_llm` return the agreement, and persist only if `self.votes <= 1 or agree >= 2`. Optionally
  also keep such results out of `_mem` (or give them a TTL) so that CMP-01's retry can revisit them.
- **Tests:** `test_no_majority_result_is_not_persisted_to_jsonl`, `test_single_surviving_vote_is_not_persisted_to_jsonl` (both FAIL).

## CMP-04: a candidate with guard problems is activated when the other votes fail
- **Severity:** P3 (design observation)
- **Spec:** D9 / the brief: "never a partially valid rule being activated".
- **Where:** `app/rules/compiler.py:351-366` (`_compile_llm_once` keeps the best candidate even with problems), `:312-318` (vote choice).
- **Scenario:** one vote returns `value: 500` for a text that says 5000 (guard: "the number 5000 in the text is not used");
  every other attempt fails. The rule is activated with 500. It is schema-valid, but the guard knows it is wrong. It is not
  persisted (good), but it stays in `_mem` for the life of the process.
- **Expected (arguable):** a candidate with guard problems and no agreeing vote is treated as a failure (never matching)
  and retried after the backoff.
- **Smallest fix:** in `_compile_llm`, if `chosen.problems and agree < 2`, raise CompileError.
- **Test:** `test_guard_problem_candidate_with_failed_votes_is_activated` (PASS: it documents the current behaviour).

## CMP-05: one rule with a null or non-comparable priority wipes the WHOLE ruleset
- **Severity:** P3 (the input would have to be malformed; there is no upstream validation of `priority`)
- **Spec:** RL §1.8 / D5 (never 422, keep the other rules working).
- **Where:** `app/rules/compiler.py:453` `rules.sort(key=lambda x: (x["priority"], x["id"]))` raises TypeError → the
  `except` in `get()` returns `rules: []`, with every id failed. The engine's own sort (`engine.py:133`) has the same weakness, minus `str(id)`.
- **Expected:** the bad rule is dropped (or sorted last); the others keep working.
- **Smallest fix:** `key=lambda x: (x["priority"] if isinstance(x["priority"], (int, float)) else float("inf"), str(x["id"]))`.
- **Test:** `test_bad_priority_type_does_not_wipe_whole_ruleset` (FAIL).

## CMP-06: an unknown fact name from the LLM becomes UNDEFINED silently (no retry, no guard complaint)
- **Severity:** P3 (only reachable in the JSON-mode fallback or if the strict schema stops enumerating facts)
- **Where:** `app/rules/schema.py:248` `normalize_facts`.
- **Scenario:** the model answers `event.amount_usd` for "the amount" → the leaf becomes `UNDEFINED:event.amount_usd` →
  the rule never matches, with `problems == []` and votes 2/2.
- **Smallest fix:** in `guards.check`, report an unknown (non-"UNDEFINED") fact name as a problem, so the attempt is retried.
- **Test:** `test_unknown_fact_becomes_undefined_never_a_live_leaf` (PASS: it documents the behaviour).

---

## Live wording test (real gpt-5.4-mini, low effort, NW_COMPILE_VOTES default 2, use_stores=False)

45 new texts (w01–w45). None of them is in `tests/compiler_eval/corpus.jsonl` or `tests/live/hard_corpus.jsonl`. Each has an
expected compiled form written by hand, compared by `vote_key`. They cover: outcome first and outcome last, two-sentence rules,
"three things come together", "on top of both of those either", "all of these", "any one of these", "not" over all/any groups,
"something other than", "missing or null" (and "equal to null" → eq null), the number 1/0 on booleans, the string "7000"/"false",
true/false/null, the rails RTGS/NPSB/BEFTN/INTERNAL, segments BUSINESS/STUDENT, age bands 60+/26-35, ONLINE/POS, Bangla quotes,
every near-twin family (out_count_15m/20m vs out_cnt_60m, out_sum_90m vs out_sum_30m_inc, card_txn_15m/card_30m/card_count_10m,
card_max_30m, small_card_10m, cash_count_60m vs cashouts_10m, cash_max_45m vs tr_max_60m, dev_fail_30m vs failed_logins_30m,
devices_60m, last_memo vs last_out_memo, mins_since_fail/reset/login/out/device_change/sim_swap, new_device, last_reset_method,
bills_20m, cust_amt_60m, out_new_sum_90m, senders_15m), the built-ins (hour, geo_is_home, amount_pct_of_monthly_avg,
balance (including negative values), first_seen_days, mins_since_beneficiary_add, confirmed_fraud), UNDEFINED (a 90-minute
failed-login window, the payee's bank country, the device risk score, agents/senders with the current event excluded),
empty any/not_in lists, every reason including "with no fraud reason", and an outcome that looks wrong ("approve it as mule
activity").

| batch | texts | correct by meaning | misses | notes |
|---|---|---|---|---|
| 1 (w01–w28) | 28 | **28/28** | 0 | all votes 2/2, 1.5–2.5 s each, 56 calls |
| 2 (w29–w45) | 17 | **15/17** | w34, w39 | both misses are `CompileError: 429` (org TPM saturated by parallel auditors), NOT mistranslations. Five texts had votes=1/1, one 1/2 (w35, still correct) |
| reruns of misses | 2 x 5 | w34 5/5, w39 5/5 | 0/10 wrong | both texts are fine when the API answers |

**Accuracy by meaning: 43/45 = 95.6% overall. Among compiles that returned a result: 45/45 = 100%, with zero mistranslations.**
Total LLM calls: 56 + 97 = 153 (the counter includes the 429-rejected calls; there were 76 rate-limit log lines).
The misses:
- w34 "If the customer's latest successful login was 3 minutes ago or less, and this account made 2 or more bill payments in the
  20 minutes before this one, hold it as an account takeover, and keep checking the rest." Expected
  `all[f.mins_since_login lte 3, f.bills_20m gte 2]` HOLD/ACCOUNT_TAKEOVER. Got: CompileError (429 x 6). Rerun: 0/5 wrong.
- w39 "If it is not the case that the merchant's country is missing or null, and whether this is a transfer to a payee this
  customer has never paid before equals the number 0, approve it ..." Expected
  `all[not(event.merchant.country is_missing), counterparty.is_new eq 0]` APPROVE/NONE. Got: CompileError (429 x 6). Rerun: 0/5 wrong.

Conclusion: the wording conventions are handled robustly. The live risk is **availability** (CMP-01/02/03), not translation.

---

## Tests run

| test | result |
|---|---|
| `test_persistent_fault_is_a_clean_failure[http_429, http_500, conn_error, timeout, malformed_json, truncated, refusal, wrong_op, str_value_for_gte, bool_value_for_gte, bad_reason, freeze_on_hold_str, empty, not_object]` (14) | PASS |
| `test_one_bad_vote_then_good_votes_give_the_valid_rule[...same 14]` | PASS |
| `test_unknown_fact_becomes_undefined_never_a_live_leaf` | PASS (CMP-06 documented) |
| `test_400_schema_rejection_falls_back_to_json_mode_once` | PASS |
| `test_guard_problem_candidate_with_failed_votes_is_activated` | PASS (CMP-04 documented) |
| `test_no_majority_result_is_not_persisted_to_jsonl` | **FAIL → CMP-03** |
| `test_single_surviving_vote_is_not_persisted_to_jsonl` | **FAIL → CMP-03** |
| `test_stampede_20_concurrent_compiles_make_two_calls` (20 compiles + 5 handles → 2 calls) | PASS |
| `test_stampede_with_disagreement_makes_three_calls` | PASS |
| `test_get_returns_on_time_with_partial_then_more` (get(0.2) → partial in <0.35 s, then complete) | PASS |
| `test_get_with_zero_timeout_never_blocks` | PASS |
| `test_handle_recovers_after_transient_failure` | **FAIL → CMP-01** |
| `test_prefetch_failure_poisons_the_live_handle` | **FAIL → CMP-01** |
| `test_backoff_prevents_storm` (50 handles + 50 compiles in backoff → 0 extra calls) | PASS |
| `test_calls_per_failed_text_under_persistent_429` (= 6 calls) | PASS (CMP-02 evidence) |
| `test_backoff_expiry_retries_once` (10 concurrent callers after expiry → 2 calls) | PASS |
| `test_same_id_different_text_across_rulesets` (also across compilers via the JSONL) | PASS |
| `test_same_text_different_priority_and_ids` | PASS |
| `test_disabled_rules_are_never_compiled` (False, "true", missing) | PASS |
| `test_same_text_enabled_in_one_ruleset_disabled_in_next` | PASS |
| `test_fixtures_first_even_in_llm_mode_with_voting` | PASS |
| `test_jsonl_written_once_for_clean_result` | PASS |
| `test_bad_priority_type_does_not_wipe_whole_ruleset` | **FAIL → CMP-05** |
| `tests/audit/live_wording.py` (45 texts, real model) | 43/45 (2 x 429), 45/45 of the compiles that returned |
