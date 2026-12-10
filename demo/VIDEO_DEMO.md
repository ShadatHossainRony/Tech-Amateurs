# Night Watch: video demonstration guide

**Length:** about 5 minutes (opening 20 s, 13 steps of about 20 s, closing 20 s).
**Target:** the live service at `https://tech-amateurs.shadathossainrony.dev`.
**Rehearsed:** `bash demo/rehearse.sh` passed 26/26 checks against production at 20:44 on 10 Dec. Run it once
more right before recording. It also makes sure the mid-night rule is already compiled and cached, so the
recording is fast and identical.

## Before recording

```bash
cd Tech-Amateurs          # the repo folder (default clone name)
bash demo/rehearse.sh     # must end with "failed: 0"
clear
source demo/setup.sh      # fresh session ids for the recording + helpers: post, wave, rush
```

Terminal tips: font size 16+, at least 120 columns. Have `demo/DEMO_CHEATSHEET.md` open on a second screen.

---

## Opening narration (about 50 words)

"This is Night Watch, our real-time fraud rule engine for Byte City Bank. The bank's risk desk writes its fraud
rules in plain English and changes them mid-night. Our service compiles them, keeps every balance exact, and
stays correct when events arrive late, twice or out of order. Everything you'll see runs live on our deployed
server."

---

### Demo 01: The service is live

**Say:** "Our backend is deployed on a VPS behind HTTPS. A single health call shows it's ready."

```bash
curl -sS "$BASE_URL/health" | jq
```

**Expect:** `{"status": "ok"}`. **Highlight:** it's live over HTTPS.

---

### Demo 02: A night starts, with its rules in plain English

**Say:** "A night begins with two accounts and three fraud rules written in English. Our compiler turns each
sentence into an exact, validated rule, using an LLM once per rule and then a cache."

```bash
jq -r '.config.rules.rules[] | "\(.id) (priority \(.priority)): \(.text)"' "$DEMO_DIR/payloads/01_session_start.json"
post 01_session_start
```

**Expect:** the three rule texts, then `"decision": "ACK"`, HTTP 200. **Highlight:** the rules are ordinary
English sentences.

---

### Demo 03: An ordinary payment

**Say:** "Rahim pays rent to a payee he has paid before. It's approved, the balance drops from 100,000 to
95,000, and we report every fact the rules looked at."

```bash
post 02_transfer_known_payee
```

**Expect:** `APPROVE`, `balance_after: 95000`, facts `f.mins_since_sim_swap: null`, `counterparty.is_new: false`,
`f.failed_logins_45m: 0`. **Highlight:** balance and facts.

---

### Demo 04: Suspicious activity, delivered out of order

**Say:** "Now an attacker strikes: two failed logins, then a SIM swap. The network delivers them in the wrong
order, SIM swap first. We put them back in sequence before applying them."

```bash
wave 05_sim_swap 04_login_failed 03_login_failed
```

**Expect:** three `ACK` lines arriving out of order. **Highlight:** they were sent in reverse; the next step proves
they were applied in order.

---

### Demo 05: The fraudulent transfer is held

**Say:** "The attacker sends 15,000 to a brand-new payee. The rule sees two failed logins and a SIM swap ten
minutes ago, so the money is held for analysts. The amount is reserved."

```bash
post 06_transfer_new_payee
```

**Expect:** `HOLD`, `["ACCOUNT_TAKEOVER"]`, `matched_rules: ["R-ATO-03"]`, `balance_after: 80000`, facts
`f.mins_since_sim_swap: 10`, `counterparty.is_new: true`, `f.failed_logins_45m: 2`.
**Highlight:** the facts come from the out-of-order history, and 15,000 is reserved.

---

### Demo 06: A duplicate does not move money twice

**Say:** "The same transfer arrives again, a network retry. We return exactly the first answer and reserve
nothing extra. Still 80,000."

```bash
post 06_transfer_new_payee
```

**Expect:** the identical response, `balance_after: 80000`. **Highlight:** same answer, no double reservation.

---

### Demo 07: The analyst confirms fraud

**Say:** "An analyst marks the transfer as fraud. The reserved 15,000 goes back to Rahim, and the payee is now a
known fraudster for the rest of the night."

```bash
post 07_verdict_fraud
```

**Expect:** `ACK`. **Highlight:** the next two steps show both effects.

---

### Demo 08: Another customer tries to pay the fraudster

**Say:** "A different customer now tries to pay the same payee. The confirmed-fraud fact is true, so it's declined
as mule activity."

```bash
post 08_other_customer_to_fraudster
```

**Expect:** `DECLINE`, `["MULE_ACTIVITY"]`, `matched_rules: ["R-MULE"]`, `counterparty.confirmed_fraud: true`,
`balance_after: 50000`. **Highlight:** what we learned protects every customer.

---

### Demo 09: The attacker comes back bigger, and the account is frozen

**Say:** "The attacker returns with 60,000. That breaks the stricter rule: decline, freeze the account, stop.
The balance shows the earlier hold was released, 95,000."

```bash
post 09_attacker_returns
```

**Expect:** `DECLINE`, `["ACCOUNT_TAKEOVER"]`, `matched_rules: ["R-ATO-02"]`,
`actions: [{"type":"FREEZE","account_id":"A-101"}]`, `balance_after: 95000`. **Highlight:** the FREEZE action and
the released hold.

---

### Demo 10: A frozen account can receive money but not send it

**Say:** "Any further payment from the frozen account is declined before the rules even run. His salary still
lands, so the balance rises to 120,000."

```bash
post 10_frozen_transfer; post 11_salary_into_frozen
```

**Expect:** `DECLINE ["ACCOUNT_FROZEN"]` with `matched_rules: []`, then `APPROVE`, `balance_after: 120000`.
**Highlight:** pipeline order: the frozen check comes first, and money in always lands.

---

### Demo 11: The desk changes the rules mid-night

**Say:** "The desk replaces the whole ruleset mid-night with a new English rule. The next payment is judged by
the new rules, and the reported facts change with them."

```bash
jq -r '.rules.rules[] | "\(.id): \(.text)"' "$DEMO_DIR/payloads/12_rules_update.json"
post 12_rules_update; post 13_big_spender
```

**Expect:** `ACK`, then `HOLD`, `["SOCIAL_ENGINEERING_SCAM"]`, `matched_rules: ["R-SPEND"]`,
`txn.amount_pct_of_monthly_avg: 350`, `balance_after: 15000`. **Highlight:** the new rule is live, and the facts
now follow the new ruleset.

---

### Demo 12: Rush hour, ten withdrawals at the same moment

**Say:** "A new night: an account with 50,000 and ten simultaneous cash-outs of 10,000, sent in random order.
Exactly five succeed, in sequence order. The balance never goes negative."

```bash
post rush_01_session_start; rush
```

**Expect:** seq 2–6 `APPROVE` with balances 40000 → 0, seq 7–11 `DECLINE INSUFFICIENT_FUNDS`.
**Highlight:** sent in random order, decided in sequence order, no overspend.

---

### Demo 13: A lost event, its late copy, and broken input

**Say:** "Event 12 is lost on the network. Event 13 waits about two seconds, then we move on. When event 12
finally arrives, it's rejected as stale, and malformed JSON gets a precise error."

```bash
post rush_13_salary
post rush_12_lost_cashout
curl -sS "$BASE_URL/decide" -H 'Content-Type: application/json' -d '{"session_id": "x", "seq": ' | jq
```

**Expect:** `APPROVE` after about 2–3 s (balance 7000), then HTTP 409 `{"error": "STALE_SEQ"}`, then
`{"error": "MALFORMED_JSON"}`. **Highlight:** one combined gap timer, a bounded wait, exact error codes.

---

## Closing narration (about 45 words)

"So: English rules compiled once, validated, cached and voted on. Every balance, hold and freeze stays exact,
even with duplicates, lost events and out-of-order delivery. Ten payments at once never overspend, and every
answer comes well inside the eight-second limit. Thank you."

---

## What we verified (for the judges, if asked)

- **Full test suite:** 146 tests, including the organizers' Night 0 (40/40 checks) and four independently derived
  nights (1,322 checks).
- **Production audit:** live checks pass on the deployed service (see `audit/`).
- **LLM compiler (gpt-5.4-mini with voting):** 57/57 on our corpus, 16/16 hard cases by meaning, 45/45 new
  official-style wordings in the audit.
