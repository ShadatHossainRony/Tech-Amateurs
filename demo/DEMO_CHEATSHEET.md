# Recording cheat sheet

**Setup (off camera):** `bash demo/rehearse.sh` (must end with `failed: 0`) → `clear` → `source demo/setup.sh`

**Open:** "This is Night Watch, our real-time fraud rule engine for Byte City Bank. The risk desk writes fraud rules
in plain English and changes them mid-night. We compile them, keep every balance exact, and stay correct when
events arrive late, twice or out of order. All of this runs live."

| # | Say | Run |
|---|---|---|
| 1 | "Deployed on a VPS behind HTTPS, and ready." | `curl -sS "$BASE_URL/health" \| jq` |
| 2 | "A night starts: two accounts, three fraud rules in plain English, compiled into exact rules." | `jq -r '.config.rules.rules[] \| "\(.id): \(.text)"' "$DEMO_DIR/payloads/01_session_start.json"; post 01_session_start` |
| 3 | "Rent to a known payee: approved, 95,000 left, and every fact the rules read." | `post 02_transfer_known_payee` |
| 4 | "Attack: two failed logins and a SIM swap, delivered in the wrong order. We re-sequence them." | `wave 05_sim_swap 04_login_failed 03_login_failed` |
| 5 | "15,000 to a new payee: two failed logins, SIM swap ten minutes ago, so HOLD. 15,000 reserved." | `post 06_transfer_new_payee` |
| 6 | "A network retry of the same transfer: identical answer, no second reservation." | `post 06_transfer_new_payee` |
| 7 | "The analyst confirms fraud: money released, payee marked as a fraudster." | `post 07_verdict_fraud` |
| 8 | "Another customer pays that fraudster: declined as mule activity." | `post 08_other_customer_to_fraudster` |
| 9 | "The attacker returns with 60,000: declined and the account frozen. The hold was released: 95,000." | `post 09_attacker_returns` |
| 10 | "The frozen account can't send, but its salary still lands: 120,000." | `post 10_frozen_transfer; post 11_salary_into_frozen` |
| 11 | "The desk swaps the rules mid-night. The next payment follows the new rule and the facts change." | `jq -r '.rules.rules[] \| "\(.id): \(.text)"' "$DEMO_DIR/payloads/12_rules_update.json"; post 12_rules_update; post 13_big_spender` |
| 12 | "Rush hour: ten 10,000 cash-outs at once from 50,000, in random order. Exactly five pass, in order." | `post rush_01_session_start; rush` |
| 13 | "Event 12 is lost: 13 waits about two seconds and moves on. The late copy is stale; broken JSON gets a precise error." | `post rush_13_salary; post rush_12_lost_cashout; curl -sS "$BASE_URL/decide" -H 'Content-Type: application/json' -d '{"session_id": "x", "seq": ' \| jq` |

**Close:** "English rules compiled once, validated, cached and voted on. Every balance, hold and freeze exact, even
with duplicates, lost and out-of-order events. Ten payments at once never overspend, and every answer is well
inside eight seconds. Thank you."
