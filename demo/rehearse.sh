#!/usr/bin/env bash
# Rehearse the whole video demo against $BASE_URL and check every expected result.
#   bash demo/rehearse.sh                      # production
#   BASE_URL=http://localhost:8000 bash demo/rehearse.sh
# Prints PASS/FAIL for every check and exits non-zero if anything failed. Uses fresh session ids.
set -u
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/setup.sh" || exit 1

FAILS=0; CHECKS=0
send() {  # send <payload> -> sets BODY, CODE, TIME
  local out; out=$(mktemp)
  read -r CODE TIME < <(_payload "$1" | curl -sS -o "$out" -w '%{http_code} %{time_total}\n' \
      -H 'Content-Type: application/json' --data-binary @- "$BASE_URL/decide")
  BODY=$(cat "$out"); rm -f "$out"
}
check() {  # check <label> <jq expression that must be true on BODY>
  CHECKS=$((CHECKS + 1))
  if [ "$(printf '%s' "$BODY" | jq -c "$2" 2>/dev/null)" = "true" ]; then
    printf '  PASS  %-58s (HTTP %s, %.2fs)\n' "$1" "$CODE" "$TIME"
  else
    FAILS=$((FAILS + 1))
    printf '  FAIL  %-58s HTTP %s body=%s\n' "$1" "$CODE" "$BODY"
  fi
}
ACK='.decision=="ACK" and .reason_codes==["NONE"] and .matched_rules==[] and .actions==[]'

echo "== 1 health";            BODY=$(curl -sS "$BASE_URL/health"); CODE=200; TIME=0; check "health ok" '.status=="ok"'
echo "== 2 session start";     send 01_session_start;  check "ACK" "$ACK"
echo "== 3 known payee";       send 02_transfer_known_payee
check "APPROVE, balance 95000" '.decision=="APPROVE" and .reason_codes==["NONE"] and .balance_after==95000'
check "facts: no sim swap, not new, 0 recent, 0 failed" '.facts["f.mins_since_sim_swap"]==null and .facts["counterparty.is_new"]==false and .facts["f.out_count_10m"]==0 and .facts["f.failed_logins_45m"]==0 and .facts["counterparty.confirmed_fraud"]==false'
echo "== 4 out-of-order wave (sim swap first, logins later)"
wave 05_sim_swap 04_login_failed 03_login_failed
echo "== 5 suspicious transfer";  send 06_transfer_new_payee
check "HOLD as account takeover by R-ATO-03" '.decision=="HOLD" and .reason_codes==["ACCOUNT_TAKEOVER"] and .matched_rules==["R-ATO-03"] and .actions==[]'
check "15000 reserved: balance 80000" '.balance_after==80000'
check "facts: swap 10 min ago, new payee, 0 recent, 2 failed" '.facts["f.mins_since_sim_swap"]==10 and .facts["counterparty.is_new"]==true and .facts["f.out_count_10m"]==0 and .facts["f.failed_logins_45m"]==2 and .facts["counterparty.confirmed_fraud"]==false'
FIRST="$BODY"
echo "== 6 duplicate";            send 06_transfer_new_payee
CHECKS=$((CHECKS + 1)); if [ "$BODY" = "$FIRST" ]; then echo "  PASS  duplicate returns the identical response"; else FAILS=$((FAILS + 1)); echo "  FAIL  duplicate differs: $BODY"; fi
echo "== 7 analyst: FRAUD";       send 07_verdict_fraud;  check "ACK" "$ACK"
echo "== 8 other customer pays the fraudster"; send 08_other_customer_to_fraudster
check "DECLINE as mule activity by R-MULE" '.decision=="DECLINE" and .reason_codes==["MULE_ACTIVITY"] and .matched_rules==["R-MULE"]'
check "confirmed_fraud true, balance 50000" '.facts["counterparty.confirmed_fraud"]==true and .balance_after==50000'
echo "== 9 attacker returns";     send 09_attacker_returns
check "DECLINE takeover by R-ATO-02 + FREEZE" '.decision=="DECLINE" and .reason_codes==["ACCOUNT_TAKEOVER"] and .matched_rules==["R-ATO-02"] and .actions==[{"type":"FREEZE","account_id":"A-101"}]'
check "hold released by FRAUD: balance 95000" '.balance_after==95000'
check "facts: swap 30 min, new, 2 failed" '.facts["f.mins_since_sim_swap"]==30 and .facts["counterparty.is_new"]==true and .facts["f.failed_logins_45m"]==2'
echo "== 10 frozen account";      send 10_frozen_transfer
check "DECLINE ACCOUNT_FROZEN, no rules" '.decision=="DECLINE" and .reason_codes==["ACCOUNT_FROZEN"] and .matched_rules==[] and .balance_after==95000'
send 11_salary_into_frozen
check "salary still credited: 120000" '.decision=="APPROVE" and .balance_after==120000'
echo "== 11 live rules update";   send 12_rules_update; check "ACK" "$ACK"
send 13_big_spender
check "HOLD social engineering by R-SPEND" '.decision=="HOLD" and .reason_codes==["SOCIAL_ENGINEERING_SCAM"] and .matched_rules==["R-SPEND"]'
check "facts follow the new rules: pct 350; balance 15000" '.facts["txn.amount_pct_of_monthly_avg"]==350 and .facts["counterparty.confirmed_fraud"]==false and (.facts|has("f.failed_logins_45m")|not) and .balance_after==15000'
send 14_session_end; check "session end ACK" "$ACK"
echo "== 12 rush hour (separate night)"
send rush_01_session_start; check "rush night ACK" "$ACK"
RUSHOUT=$(rush); echo "$RUSHOUT" | sed 's/^/    /'
CHECKS=$((CHECKS + 1))
if [ "$(echo "$RUSHOUT" | grep -c 'APPROVE')" = 5 ] && echo "$RUSHOUT" | grep -q 'seq  6 .*APPROVE.*balance_after=0' \
   && [ "$(echo "$RUSHOUT" | grep -c 'INSUFFICIENT_FUNDS')" = 5 ] && ! echo "$RUSHOUT" | grep -q 'seq  7 .*APPROVE'; then
  echo "  PASS  exactly seq 2-6 approved, 7-11 declined, final balance 0"
else FAILS=$((FAILS + 1)); echo "  FAIL  rush hour result unexpected"; fi
echo "== 13 lost event, late copy, broken JSON"
send rush_13_salary
check "seq 13 processed after giving up seq 12 (balance 7000)" '.decision=="APPROVE" and .balance_after==7000'
awk -v t="$TIME" 'BEGIN { exit !(t >= 1.8 && t < 4.5) }' && echo "  PASS  waited ${TIME}s for the missing seq" || { FAILS=$((FAILS + 1)); echo "  FAIL  wait was ${TIME}s"; }
CHECKS=$((CHECKS + 1))
send rush_12_lost_cashout;  check "late copy rejected: 409 STALE_SEQ" '.error=="STALE_SEQ"'
BODY=$(curl -sS -H 'Content-Type: application/json' -d '{"session_id": "x", "seq": ' "$BASE_URL/decide"); CODE=400
check "broken JSON: 400 MALFORMED_JSON" '.error=="MALFORMED_JSON"'

echo
echo "checks: $CHECKS, failed: $FAILS   (SID=$SID RUSH=$RUSH)"
[ "$FAILS" -eq 0 ]
