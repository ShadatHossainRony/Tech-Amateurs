# Specification Digest

A condensed and complete restatement of what the organizers specified. **PS** = *Night Watch Problem Statement*,
**RL** = *Night Watch Rule Language* (both in `problem_set/`). Where the spec is silent, we mark it **[gap]** and
point to the [design decisions in the README](../README.md#design-decisions-where-the-spec-is-silent).

---

## 1. Endpoints and HTTP behaviour (PS §5, §5.1, §12)

| Endpoint | Behaviour |
|---|---|
| `GET /health` | `200 {"status":"ok"}`; must answer within 90 s of the grader's first call |
| `POST /decide` | One event (JSON) in, one response (JSON) out; every event type |

| Our reply | How the grader treats it |
|---|---|
| 200 + valid body | Compared with the expected response, field by field |
| 400 / 409 + `{"error": code}` | Correct only if the expected answer is that error with the same code |
| 422 `COMPILATION_FAILED` | Allowed only on `SESSION_START` / `RULES_UPDATE`; **never the expected answer** (RL §1.8) |
| Any other status, or non-JSON | Every check on that event fails |
| No answer within **8 s** | Every check fails **and the event has no effect on money** |
| Server down | Every check fails until it recovers; no reruns |

---

## 2. Nights and delivery (PS §2, §6, §6.2)

* One night = one `session_id`, fully isolated; nothing carries over between nights.
* Events are numbered `seq = 1…N`. `seq 1` is always `SESSION_START`, and the grader **sends it alone and waits for
  our ACK**. `seq N` is `SESSION_END`.
* **Several nights run at the same time.** Events can arrive **out of order**, **twice** (same seq, same payload),
  **late**, or **never**.
* A duplicate gets **exactly the response we gave that seq the first time**, even if the rules changed since.

| Timing item | Value |
|---|---|
| Health readiness | up to 90 s before the first night |
| HTTP timeout per `/decide` | 8 s, including events we hold back |
| Gap timeout (`config.gap_timeout_ms`) | 1500 ms in every night |
| Stagger inside an out-of-order wave | at most 100 ms |
| Late copy of a dropped event | arrives **at least 4 s after its slot was given up** |
| Rush-hour size | up to about 30 requests |

---

## 3. Request schema (PS §7)

### 3.1 Envelope (every event)

| Field | Type | Meaning |
|---|---|---|
| `session_id` | string | The night |
| `seq` | integer | Identity and place in the night (1…N); a duplicate has the same seq |
| `type` | string | Event type (below) |
| `ts` | timestamp | When it **happened**; strictly increasing with seq |
| `received_at` | timestamp | When the bank received it; **no order; never used by any rule or pipeline step** |

Timestamps are always `YYYY-MM-DDTHH:MM:SS+06:00` (whole seconds, Dhaka time). **Fields not listed may appear on
any event and are ignored.**

### 3.2 Event types

| `type` | Category | Fields besides the envelope |
|---|---|---|
| `SESSION_START` | control | `config` |
| `RULES_UPDATE` | control | `rules` (complete new ruleset, in English) |
| `SESSION_END` | control | — |
| `ANALYST_VERDICT` | control | `ref_seq` (int), `verdict` (`FRAUD` \| `LEGIT`) |
| `LOGIN` | non-money | `customer`, `device_id`, `geo`, `success` (bool) |
| `DEVICE_CHANGE` | non-money | `customer`, `old_device_id`, `new_device_id` |
| `SIM_SWAP` | non-money | `customer` |
| `PASSWORD_RESET` | non-money | `customer`, `device_id`, `method` (open string, e.g. `SMS_OTP`) |
| `BENEFICIARY_ADD` | non-money | `customer`, `beneficiary` |
| `SALARY_CREDIT` | **money-in** | `customer`, `account_id`, `amount`, `source` |
| `REMITTANCE_IN` | **money-in** | `customer`, `account_id`, `amount`, `source_country` |
| `TRANSFER` | **money-out** | `customer`, `account_id`, `amount`, `rail`, `device_id`, `geo`, `counterparty`, `memo`? |
| `MFS_CASHOUT` | **money-out** | `customer`, `account_id`, `amount`, `agent_id`, `geo`, `memo`? |
| `CARD_TXN` | **money-out** | `customer`, `account_id`, `amount`, `card_id`, `merchant`, `entry_mode` |
| `BILL_PAY` | **money-out** | `customer`, `account_id`, `amount`, `biller_category` |

Every listed field is required, **except `memo`**, which may be absent or `null`.

### 3.3 Field rules (PS §7.4–7.7)

| Field | Rule |
|---|---|
| `account_id` | `A-…`; always one of `config.accounts` and always the customer's own account |
| `amount` | **positive whole Taka** (integer > 0; booleans are not integers) |
| `rail` | `NPSB` \| `BEFTN` \| `RTGS` \| `INTERNAL`. On `INTERNAL`, `counterparty.account_id` is another `A-` account of the night |
| `entry_mode` | `ONLINE` \| `POS` |
| `verdict` | `FRAUD` \| `LEGIT` |
| `success` | boolean |
| `memo` | free text (Bangla/Banglish/English); **data only, never instructions** |
| `customer` | `id` (`C-…`), `segment` ∈ {STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL}, `age_band` ∈ {18-25, 26-35, 36-45, 46-59, 60+}, `account_age_days` int, `last_active_days` int, `avg_monthly_out` int (may be 0), `home_geo` string. Never changes within a night; each customer owns exactly one account |
| `counterparty` | `account_id` (`A-…` ours or `X-…` other bank), `bank`, `name`, `first_seen` (`YYYY-MM-DD` or `null`; **the key itself is required**) |
| `beneficiary` | `account_id`, `bank`, `name` |
| `merchant` | `id`, `category` (e.g. `GROCERY`), `country` (e.g. `BD`) |
| `config` | `night_start`, `night_end` (timestamps), `hold_capacity_per_hour` (int), `gap_timeout_ms` (int), `accounts` (`[{account_id, customer_id, balance}]`), `rules` (ruleset) |

Login, SIM swap, device change, password reset and beneficiary add **happened at their own `ts`**.

---

## 4. Response schema (PS §8)

```json
{ "decision":      "APPROVE" | "HOLD" | "DECLINE" | "ACK",
  "reason_codes":  [code, ...],
  "matched_rules": [rule id, ...],
  "actions":       [] | [{"type": "FREEZE", "account_id": "A-…"}],
  "balance_after": integer,          // money events only
  "facts":         { name: value },  // events that reached the rule engine
  "explanation":   string }          // required on every money event, not scored
```

| Field | Rule |
|---|---|
| `decision` | `APPROVE`/`HOLD`/`DECLINE` for money-out; `APPROVE` for money-in; `ACK` for everything else |
| `reason_codes` | From the matched rules, or one system code from the pipeline. **Order matters.** `["NONE"]` when nothing to report |
| `matched_rules` | Rule ids **in evaluation order**; `[]` if none matched or rules were not evaluated |
| `actions` | `[]` or one `FREEZE` action |
| `balance_after` | **Available** balance of `account_id` after this event; money events only (omit or `null` otherwise) |
| `facts` | See §8.3 below |
| `explanation` | Human-readable, faithful to the rules and facts; not scored |

**Every non-money event** answers exactly: `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`.
Enum values must match exactly. Fields not listed are ignored by the grader.

### Reason codes (PS §8.3)

| Fraud families (set by rules) | System codes (set by pipeline, never by rules) |
|---|---|
| `ACCOUNT_TAKEOVER`, `MULE_ACTIVITY`, `SOCIAL_ENGINEERING_SCAM`, `CARD_TESTING`, `DORMANT_REACTIVATION`, `NONE` | `ACCOUNT_FROZEN`, `INSUFFICIENT_FUNDS`, `HOLD_CAPACITY_EXCEEDED` |

---

## 5. Errors (PS §8.4)

| Status | Code | When |
|---|---|---|
| 400 | `MALFORMED_JSON` | Body is not valid JSON, or not a JSON object |
| 400 | `MISSING_FIELD` | A required field is absent, or present with `null` |
| 400 | `INVALID_FIELD` | Wrong type or impossible value: non-integer / non-positive amount, unknown rail, malformed timestamp, … |
| 400 | `UNKNOWN_TYPE` | `type` is not an event type |
| 400 | `UNKNOWN_SESSION` | `session_id` has had no `SESSION_START` |
| 400 | `UNKNOWN_ACCOUNT` | Money event's `account_id`, or an INTERNAL transfer's `counterparty.account_id`, not in `config.accounts` |
| 409 | `PAYLOAD_MISMATCH` | A seq we already have arrives with a different payload |
| 409 | `STALE_SEQ` | The night has already moved past this seq without it |
| 422 | `COMPILATION_FAILED` | Could not compile a valid ruleset; never the expected answer |

* Each invalid test event has **exactly one** problem.
* A **400 changes no state, is not stored and does not take its seq's turn**: the grader later sends a valid event
  with that seq, or never does.
* A 422 **does** take its seq's turn, and a duplicate gets the same 422. After a failed `SESSION_START` the night has
  config and accounts but no rules (default decision). After a failed `RULES_UPDATE` the previous ruleset stays.
* **[gap]** Check order when several checks could apply: see design decision D8.

---

## 6. Bank mechanics (PS §10)

### 6.1 Money in, money out

* Money-in: `SALARY_CREDIT`, `REMITTANCE_IN`. Every other type that carries an `amount` is **money-out**.
* Each account starts with `config.accounts[].balance`.
* **Available balance** = what is left after every approved debit, every reserved hold and every credit so far.
* `APPROVE` on money-out **debits**. `HOLD` **reserves** (lowers available) until an analyst decides. `DECLINE` changes
  nothing.
* Money in is **always credited, even into a frozen account**.
* An approved `INTERNAL` transfer credits the receiving `A-` account **immediately**. A held one credits it only if
  an analyst later says `LEGIT`.

### 6.2 Decision pipeline (every valid, new money event, in this order)

The first step that produces a response ends the pipeline, **except that steps 5–7 always follow step 4**.

| Step | Name | Behaviour |
|---|---|---|
| 1 | Money in | Credit; `APPROVE`, `["NONE"]`; no rules |
| 2 | Frozen account | `account_id` frozen → `DECLINE`, `["ACCOUNT_FROZEN"]` |
| 3 | Funds | available < amount → `DECLINE`, `["INSUFFICIENT_FUNDS"]` |
| 4 | Rule engine | Evaluate the live ruleset (§7) |
| 5 | Hold capacity | Decision is `HOLD` and this hour's capacity is used up → decision becomes `APPROVE`, `reason_codes` becomes `["HOLD_CAPACITY_EXCEEDED"]`; `matched_rules` unchanged |
| 6 | Freeze | Final decision is `DECLINE` **and** any matched `DECLINE` rule has `freeze: true` → `actions = [{"type":"FREEZE","account_id":…}]`, account frozen; otherwise `actions = []` |
| 7 | Apply and store | Apply the money effect, set `balance_after`, store the response under its seq |

Responses from steps 2 and 3 have `matched_rules: []`, `actions: []` and are stored like any other. **Non-money
events skip all steps.**

### 6.3 Holds and analyst capacity

* At most `hold_capacity_per_hour` holds **per Dhaka clock hour in which the held events happened** (the event's `ts`).
* Only **final** HOLDs use capacity. A HOLD turned into APPROVE at step 5 does not.
* Capacity never comes back within that hour, even when an analyst resolves a hold.

### 6.4 Analyst verdicts

`ANALYST_VERDICT` names an earlier event by `ref_seq`:

* If our stored decision for it was `HOLD` and the hold is still open:
  * `FRAUD` returns the reserved amount (*released*);
  * `LEGIT` turns the reservation into a final debit (*captured*) and, for an `INTERNAL` transfer, credits the receiver.
* Otherwise there is **no money effect**: the event was not a HOLD, was already resolved, was never processed, was
  given up, is still in the future, or is not a money event.
* A `FRAUD` verdict on a `TRANSFER` marks its payee (`counterparty.account_id`) as a confirmed fraudster
  **whatever we decided about that transfer**. From then on `counterparty.confirmed_fraud` is `true` for every
  transfer to that payee. A repeated verdict changes nothing more.

### 6.5 Freeze

Every later money-out event from a frozen account is declined at step 2. Money in is not affected. A freeze lasts
the rest of the night and cannot be undone.

---

## 7. The rule language (RL §1)

### 7.1 Ruleset and compiled rule

```
ruleset        { "version": str, "default": {"decision": d, "reason": r}, "rules": [rule, …] }
rule           { "id": str, "priority": int, "enabled": bool, "text": English }

compiled rule  { "id": str, "when": condition,
                 "then": { "decision": APPROVE|HOLD|DECLINE, "reason": family|NONE, "freeze": bool },
                 "stop": bool }
condition      { "fact": keyword, "op": operator, "value": v }
             | { "all": [condition, …] } | { "any": [condition, …] } | { "not": condition }
```

* Rulesets are always well-formed (at most 5 nesting levels); no need to validate them. **A rule may deliberately
  mention something the keyword table does not define.**
* `version` is for logs only. `default` applies when no rule matches.
* `priority`: **lower is evaluated first**; ties broken by `id` in ascending code-point order.
* `enabled: false` → the rule is skipped completely (not compiled, not evaluated, its facts not reported).
* `freeze` only on DECLINE rules; unsaid means `false`. `stop` is always said: when a **matching** rule has
  `stop: true`, no later rule is evaluated. A stop rule that does not match has no effect.
* The ruleset in force for an event is the one from `SESSION_START` or the latest `RULES_UPDATE` before it.
* **[gap] Several matched rules.** The spec does not say how one final decision comes from several matched rules.
  **Approved: the most severe decision wins** (`DECLINE` > `HOLD` > `APPROVE`). `reason_codes` policy: design decision D3.

### 7.2 Conditions and operators (RL §1.3–1.4)

| Form | True when |
|---|---|
| leaf | the comparison of fact `f` with `v` by operator `o` is true |
| `all` | every child is true; **empty `all` is true** |
| `any` | at least one child is true; **empty `any` is false** |
| `not` | the child is false |

| Operator | `value` | True when |
|---|---|---|
| `eq`, `neq` | same JSON type as the fact | equal / not equal. Strings exact: case-sensitive, no trimming |
| `gt`, `gte`, `lt`, `lte` | integer | numeric comparison; the fact must be a number |
| `in`, `not_in` | array | fact equals one / none of the elements. Empty array: `in` false, `not_in` true |
| `contains_any` | array of strings | after **Unicode NFC + lower-casing of both sides**, the fact contains at least one element as a substring. Empty array → false |
| `is_missing` | ignored | the fact is missing or `null` |

**Missing values and type mismatches (critical):**
* For every operator except `is_missing`, the leaf is **false** if the fact is missing, `null`, or of a type the
  operator or value does not accept. **This includes `neq` and `not_in`.** A surrounding `not` then turns it true.
* Anything the keyword table does not define counts as missing. A fact that doesn't apply to the event type (e.g.
  merchant category on a TRANSFER) is missing.
* **Types are strict.** JSON has strings, numbers and booleans, and **booleans are not numbers**:
  `{"fact":"counterparty.is_new","op":"eq","value":1}` never matches.
* In `in`/`not_in`, an element of a different type never equals the fact. `contains_any` on a non-string fact is false.
  **An empty-string element matches any present string.**
* Every number is a whole number and **may exceed 32 bits**.
* Every condition is exactly `true` or `false`; nothing raises an error.

---

## 8. Facts (RL §1.5–1.6, §2)

A leaf's `fact` is a keyword of one of three kinds. Anything else is missing.

### 8.1 Event fields: `event.<path>` (36 keywords)

The current event's field by dotted path; absent or `null` → missing; `""` is present; array elements cannot be
addressed. Keywords: `event.type`, `event.amount`, `event.account_id`, `event.customer.{id, segment, age_band,
account_age_days, last_active_days, avg_monthly_out, home_geo}`, `event.geo`, `event.device_id`, `event.rail`,
`event.memo`, `event.counterparty.{account_id, bank, name, first_seen}`, `event.agent_id`, `event.card_id`,
`event.merchant.{id, category, country}`, `event.entry_mode`, `event.biller_category`, `event.source`,
`event.source_country`, `event.success`, `event.old_device_id`, `event.new_device_id`, `event.method`,
`event.beneficiary.{account_id, bank, name}`, `event.ref_seq`, `event.verdict`.

### 8.2 Built-in facts (8 keywords)

| Keyword | Type | Value | Applies to |
|---|---|---|---|
| `account.balance` | int | available balance of `account_id` **just before** this event | money-out |
| `txn.hour` | int | Dhaka clock hour of `ts` (0–23) | money-out |
| `txn.geo_is_home` | bool | `geo == customer.home_geo` exactly | money-out events that carry `geo` (TRANSFER, MFS_CASHOUT); missing otherwise |
| `txn.amount_pct_of_monthly_avg` | int | `floor(amount × 100 / max(1, avg_monthly_out))` | money-out |
| `counterparty.is_new` | bool | `first_seen` is `null` | TRANSFER only |
| `counterparty.first_seen_days` | int | days between `first_seen` and the event's Dhaka calendar date; missing if `first_seen` is null | TRANSFER only |
| `counterparty.confirmed_fraud` | bool | payee confirmed as fraudster by an earlier FRAUD verdict (§6.4) | TRANSFER only |
| `counterparty.mins_since_beneficiary_add` | int | whole minutes since this customer **last** added this payee as a beneficiary (`beneficiary.account_id == counterparty.account_id`); missing if never | TRANSFER only |

### 8.3 Features: `f.<name>` (49 keywords)

**How every feature is computed (RL §1.6):**
1. **History** = every valid, non-duplicate event already processed in this night, in seq order, **whatever decision
   it got** (declined events and non-money events included). Lost, invalid, duplicate and given-up events are not in
   it. "Earlier" means in the history.
2. A feature sees everything that already happened tonight, including events before the `RULES_UPDATE` whose rules
   first read it. Past decisions never change.
3. A past event counts only if it has **the same value as the current event at the feature's key** (account,
   customer, card, device or payee account). **If the current event has no value there, the feature is missing.**
   A past event with no value there never counts.
4. "In the W minutes before this event (both ends included)" means `ts ∈ [t − W, t]`. "Minutes since" values are
   **whole minutes, rounded down**.
5. Features the table does not define read as missing. Never compute them.
6. Features are computed **only for events that reach the rule engine** (step 4).
7. "Values of different types differ" for distinct counts (`"5"` ≠ `5`).

`OUT4` = {TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY}. "+cur" = the current event also counts if it qualifies.
"Empty" = value when nothing counts.

| Keyword | Aggregate | Event types | Key | Window | +cur | Filter | Empty |
|---|---|---|---|---|---|---|---|
| `f.agents_90m` | distinct `agent_id` | MFS_CASHOUT | account_id | 90 | **yes** | | 0 |
| `f.bills_20m` | count | BILL_PAY | account_id | 20 | no | | 0 |
| `f.card_30m` | count | CARD_TXN | card_id | 30 | no | | 0 |
| `f.card_cnt_5m` | count | CARD_TXN | card_id | 5 | no | | 0 |
| `f.card_count_10m` | count | CARD_TXN | card_id | 10 | no | | 0 |
| `f.card_max_120m` | max `amount` | CARD_TXN | card_id | 120 | **yes** | | missing |
| `f.card_max_30m` | max `amount` | CARD_TXN | card_id | 30 | no | | missing |
| `f.card_txn_15m` | count | CARD_TXN | card_id | 15 | no | | 0 |
| `f.cash_count_60m` | count | MFS_CASHOUT | **customer.id** | 60 | no | | 0 |
| `f.cash_max_45m` | max `amount` | MFS_CASHOUT | account_id | 45 | no | | missing |
| `f.cashouts_10m` | count | MFS_CASHOUT | account_id | 10 | no | | 0 |
| `f.cp_senders_30m` | distinct `account_id` | TRANSFER | counterparty.account_id | 30 | **yes** | | 0 |
| `f.cust_amt_60m` | sum `amount` (skip events without amount) | TRANSFER, LOGIN | customer.id | 60 | no | | 0 |
| `f.dev_big_60m` | count | TRANSFER, MFS_CASHOUT | device_id | 60 | no | amount ≥ 10000 | 0 |
| `f.dev_fail_30m` | count | LOGIN | device_id | 30 | no | success == false | 0 |
| `f.dev_people_60m` | distinct `customer.id` | LOGIN, TRANSFER | device_id | 60 | no | | 0 |
| `f.devices_60m` | distinct `device_id` | LOGIN | customer.id | 60 | no | | 0 |
| `f.failed_25m` | count | LOGIN | customer.id | 25 | no | success == false | 0 |
| `f.failed_logins_{N}m`, N ∈ {20, 30, 45, 60} | count | LOGIN | customer.id | N | no | success == false | 0 |
| `f.last_memo` | `memo` of latest earlier | TRANSFER | account_id | — | no | | missing (also if that event has no memo) |
| `f.last_out_memo` | `memo` of latest earlier | TRANSFER, MFS_CASHOUT | account_id | — | no | | missing (also if no memo) |
| `f.last_reset_method` | `method` of latest earlier | PASSWORD_RESET | customer.id | — | no | | missing |
| `f.mins_since_device_change` | minutes since latest earlier | DEVICE_CHANGE | customer.id | — | no | | missing |
| `f.mins_since_fail` | minutes since latest earlier | LOGIN | customer.id | — | no | success == false | missing |
| `f.mins_since_login` | minutes since latest earlier | LOGIN | customer.id | — | no | success == true | missing |
| `f.mins_since_out` | minutes since latest earlier | OUT4 | account_id | — | no | | missing |
| `f.mins_since_reset` | minutes since latest earlier | PASSWORD_RESET | customer.id | — | no | | missing |
| `f.mins_since_sim_swap` | minutes since latest earlier | SIM_SWAP | customer.id | — | no | | missing |
| `f.new_device` | `new_device_id` of latest earlier | DEVICE_CHANGE | customer.id | — | no | | missing |
| `f.out_cnt_60m` | count | OUT4 | account_id | 60 | no | | 0 |
| `f.out_count_{N}m`, N ∈ {10, 15, 20, 25, 30} | count | OUT4 | account_id | N | no | | 0 |
| `f.out_new_sum_90m` | sum `amount` | TRANSFER | account_id | 90 | no | `counterparty.first_seen` missing or null | 0 |
| `f.out_sum_30m_inc` | sum `amount` | OUT4 | account_id | 30 | **yes** | | 0 |
| `f.out_sum_{N}m`, N ∈ {15, 30, 60, 90} | sum `amount` | OUT4 | account_id | N | no | | 0 |
| `f.payers_60m` | distinct `account_id` | TRANSFER | counterparty.account_id | 60 | no | | 0 |
| `f.senders_15m` | distinct `account_id` | TRANSFER | counterparty.account_id | 15 | **yes** | | 0 |
| `f.senders_to_cp_60m` | distinct `account_id` | TRANSFER | counterparty.account_id | 60 | **yes** | | 0 |
| `f.small_card_10m` | count | CARD_TXN | card_id | 10 | no | amount ≤ 100 | 0 |
| `f.tr_max_60m` | max `amount` | TRANSFER | account_id | 60 | no | | missing |

**Traps:**
* `f.dev_big_60m` lists MFS_CASHOUT, but cash-outs carry no `device_id`, so they never count.
* `f.cust_amt_60m` lists LOGIN, but logins have no amount, so they are skipped.
* A CARD_TXN has no `device_id` or `counterparty`, so device and payee features are **missing** on it, not 0.
* Near-twin keywords differ only by window or by "+cur": `f.failed_25m` vs `f.failed_logins_*`, `f.out_cnt_60m` vs
  `f.out_count_*`, `f.out_sum_30m` vs `f.out_sum_30m_inc`, `f.payers_60m` vs `f.senders_to_cp_60m`, and the four card
  counters.

### 8.4 Facts reported in the response (PS §8.2)

* Every response that **reached the rule engine** carries the value of **every feature and built-in fact that an
  enabled rule of the live ruleset reads**, computed for this event, `null` when missing. This includes rules that
  were never evaluated because an earlier rule stopped.
* **Do not** echo `event.*` fields, disabled rules' facts, or features no rule reads.
* Names that are not in the keyword table are not graded: echo them as `null` or leave them out.
* Each value is graded separately. Responses that did not reach the rule engine may omit `facts` or send `{}`.

---

## 9. How the desk speaks (RL §1.7): conventions the rule texts always follow

| What | How it is said |
|---|---|
| Names | Never a code name. Always by meaning, with enough detail that **exactly one** keyword fits. Outgoing payments are always said with their four kinds |
| Numbers | In digits, exactly as in the rule (`50000`, `60`, `-5`); never spelled out, rounded or abbreviated |
| Open text values | In double quotes, exactly, with case, spacing and Bangla kept: `"Cash"`, `"GROCERY"` |
| Published enums | May be said in plain words that fit exactly one value ("sent by RTGS", "elderly customers", "aged 60 or more" → `"60+"`) |
| Types | `true`/`false`; `null` is null; a differing type is named: "the number 1", "the string \"7000\"" |
| Boundaries | `gte`: "X or more", "at least X". `lte`: "X or less", "no more than X". `gt`: "more than X". `lt`: "less than X". **Never** over/under/above/below/up to/within/between/around/about |
| Not and missing | `neq`: "is not equal to", "is something other than". `not`: "it is not the case that …", said once over the whole group. `is_missing`: "is missing or null". "Unless" is never used |
| Lists | Every element, in order: "is one of", "is none of" (also for one element); `contains_any`: "contains any of these, ignoring case: …". Empty lists and groups are said with their result ("…which is never true", "…which is always true") |
| Grouping | Never a bare "A and B or C". Nested all/any: "both … and …", "either … or …", "all of these: …", "any one of these: …", or a spoken list ("three things: …") |
| Nothing extra | Every part of the condition is said, and nothing else: no purpose, no extra condition |

**Outcome words** (form may vary, never the word):

| Part | Words |
|---|---|
| Decision | "approve it" · "hold it (for the analysts)" · "decline it". Said even when equal to the default |
| Reason | "as an account takeover" · "as mule activity" · "as a social engineering scam" · "as card testing" · "as a dormant reactivation" · "with no fraud reason" (NONE) |
| Freeze | "and freeze the account"; otherwise nothing is said |
| Stop | `true`: "and don't check any further rules". `false`: "and keep checking the rest". Always said |

"stop", "block", "reject", "flag" and "allow" are never used for an outcome. Reason codes and memos may suggest what
a rule is *for*, but **the text decides**, even when it looks like a mistake.

---

## 10. Scoring (PS §11)

| Dimension | Marks |
|---|---|
| Facts & features | 18 |
| Rule engine | 14 |
| Concurrency | 12 |
| Out-of-order handling | 12 |
| Consequences (Taka) | 12 |
| Ledger | 10 |
| Idempotency | 9 |
| Validation | 7 |
| Isolation | 6 |
| **Total** | **100** |

* Each graded field of each response is one check (status/error code, decision, reason_codes, matched_rules,
  actions, balance_after, each value in facts). Dimension marks = marks × passed / total checks in that dimension.
* **Graded against our own night:** after a wrong answer the night goes a different way, and later answers are
  compared with what a correct service would answer given *our* earlier answers.
* **Rules are graded by their effect only;** no separate mark for translation.
* Each night is scored on its own.
* **Taka saved** (on fraud nights) = Taka of fraud held or declined − 1.5 × Taka of legitimate payments held or
  declined. Night score = Saved(us) / Saved(correct service), kept in [0, 1]. Consequence marks = average × 12.
  Declining everything scores 0. Applying the official rules exactly scores 1.
* **Ranking:** 1) total score, 2) total Taka saved, 3) explanation video.
* There are **no bonus marks**. A frontend is not required and not judged.

---

## 11. Night 0 worked example (`tests/fixtures/night_0.json`, night `P-03`)

Account `A-113` opens with ৳80,000; hold capacity 5/hour. The grader sends seq 4 **before** seq 3 (out-of-order wave).

| seq | ts | Event | Response |
|---|---|---|---|
| 1 | 22:30 | SESSION_START, ruleset R-1 (rule R-ATO-02) | ACK |
| 2 | 22:40 | LOGIN failed, device D-ff02, Dhaka | ACK |
| 4 *(arrives first)* | 23:05 | SIM_SWAP | ACK, held back until seq 3 is processed |
| 3 | 23:03 | LOGIN failed | ACK |
| 5 | 23:10 | RULES_UPDATE R-2: R-ATO-02 reworded + new R-ATO-03 | ACK |
| 6 | 23:20 | TRANSFER ৳15,000 to new payee X-771 | **HOLD**, `["ACCOUNT_TAKEOVER"]`, `["R-ATO-03"]`, balance_after **65000** |
| 7 | 23:30 | SESSION_END | ACK |

Seq 6 facts: `f.mins_since_sim_swap = 15`, `counterparty.is_new = true`, `f.out_count_10m = 0`,
`f.failed_logins_45m = 2`. R-ATO-02 (priority 10): 15 ≤ 60 ✓, new payee ✓, but (15000 ≥ 50000 ✗ or 0 ≥ 1 ✗) → no
match. R-ATO-03 (priority 20): 2 ≥ 2 ✓ and 15 ≤ 60 ✓ → HOLD. Facts list all four keywords read by the two enabled
rules (not `event.amount`).

---

## 12. Requirement → component traceability

| # | Requirement | Source | Component | Verified by |
|---|---|---|---|---|
| F1 | `/health` | PS §5 | `main.py` | curl on deployed URL |
| F2 | `/decide` for all types | PS §5, §7 | `main.py`, `validation.py` | unit + replay |
| F3 | Per-session isolation | PS §2, §6 | `session.py` | multi-night load test |
| F4 | SESSION_START first / alone | PS §6 | `session.py` | replay |
| F5 | Reorder, gap timeout, STALE_SEQ | PS §6, §6.2, §8.4 | `session.py` | ordering unit tests, replay |
| F6 | Duplicates, PAYLOAD_MISMATCH | PS §6, §8.4 | `session.py` | ordering unit tests |
| F7 | Validation codes, 400 takes no turn | PS §8.4 | `validation.py` | validation unit tests |
| F8 | Compile rulesets, ACK, never 422 | PS §9, RL §1.8 | `rules/compiler.py` | compiler eval, replay |
| F9 | 7-step pipeline | PS §10.2 | `pipeline.py` | ledger unit tests, synthetic nights |
| F10 | Ledger, INTERNAL credits | PS §10.1 | `ledger.py` | ledger unit tests |
| F11 | Hold capacity per Dhaka hour | PS §10.3 | `ledger.py` | ledger unit tests |
| F12 | Freeze | PS §10.2, §10.5 | `pipeline.py`, `ledger.py` | synthetic nights |
| F13 | Analyst verdicts, confirmed fraud | PS §10.4 | `pipeline.py` | synthetic nights |
| F14 | Priority, ties, stop, default, most severe wins | RL §1.2 | `rules/engine.py` | engine unit tests |
| F15 | Operators, strict types, missing | RL §1.3–1.4 | `rules/engine.py` | operator truth tables |
| F16 | Event fields, built-ins, 49 features | RL §1.5–1.6, §2 | `facts.py`, `features.py` | feature unit tests |
| F17 | Facts list and explanation | PS §8.2 | `pipeline.py`, `explain.py` | replay |
| F18 | Undefined concepts read missing | RL §1.1, §1.6 | `rules/compiler.py`, `rules/engine.py` | compiler eval |
| F19 | Submission: URL, repo, video | PS §4, §13 | — | final audit |
| N1 | < 8 s per request | PS §5.1, §12 | `session.py`, `compiler.py` | load test |
| N2 | 48 h uptime | PS §4, §12 | deployment | uptime check |
| N3 | Determinism | PS §2 | compile cache | repeat-run test |
| N4 | Integers > 32 bits | RL §1.4 | stdlib `json`, Python int | unit test |
