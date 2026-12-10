#!/usr/bin/env bash
# Night Watch demo setup. SOURCE it (don't run it):   source demo/setup.sh
#
# Gives you:
#   $BASE_URL   the deployed service (override: BASE_URL=http://localhost:8000 source demo/setup.sh)
#   $SID        a fresh session id for the main story      $RUSH  a fresh id for the rush-hour night
#   post FILE   send one payload, pretty-print the answer, then "HTTP <code> in <time>"
#   wave F...   send several payloads at the same time (50 ms apart, in the order given)
#   rush        fire the 10 rush-hour cash-outs concurrently in random order, then print a table

DEMO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export DEMO_DIR
export BASE_URL="${BASE_URL:-https://tech-amateurs.shadathossainrony.dev}"
export SID="NW-DEMO-$(date +%H%M%S)-$RANDOM"
export RUSH="NW-RUSH-$(date +%H%M%S)-$RANDOM"

for tool in curl jq sed shuf; do
  command -v "$tool" >/dev/null || { echo "missing dependency: $tool" >&2; return 1 2>/dev/null || exit 1; }
done

_payload() {  # print a payload with the session ids filled in
  sed -e "s/__SID__/$SID/g" -e "s/__RUSH__/$RUSH/g" "$DEMO_DIR/payloads/$1.json"
}

post() {  # post <payload-name>
  local out code t
  out=$(mktemp)
  read -r code t < <(_payload "$1" | curl -sS -o "$out" -w '%{http_code} %{time_total}\n' \
      -H 'Content-Type: application/json' --data-binary @- "$BASE_URL/decide")
  jq . "$out" 2>/dev/null || cat "$out"
  printf '\033[2m→ HTTP %s in %.2fs\033[0m\n' "$code" "$t"
  rm -f "$out"
}

wave() {  # wave <payload> <payload> ...   (sent concurrently, 50 ms apart)
  local i=0 f
  for f in "$@"; do
    (
      sleep "$(printf '0.%02d' $((i * 5)))"
      out=$(_payload "$f" | curl -sS -w ' %{http_code} %{time_total}' -H 'Content-Type: application/json' \
          --data-binary @- "$BASE_URL/decide")
      printf 'sent %-18s → %s\n' "$f" "$out"
    ) &
    i=$((i + 1))
  done
  wait
}

rush() {  # 10 cash-outs of 10000 from a 50000 account, all at once, in random order
  local dir s
  dir=$(mktemp -d)
  for s in $(seq 2 11 | shuf); do
    ( _payload "$(printf 'rush_%02d_cashout' "$s")" | curl -sS -o "$dir/$s.json" -w '%{http_code}' \
        -H 'Content-Type: application/json' --data-binary @- "$BASE_URL/decide" > "$dir/$s.code" ) &
  done
  wait
  for s in $(seq 2 11); do
    jq -r --arg s "$s" --arg c "$(cat "$dir/$s.code")" \
      '"seq \($s | tonumber | tostring | (if length < 2 then " " + . else . end))  HTTP \($c)  \(.decision)  \(.reason_codes | join(","))  balance_after=\(.balance_after)"' \
      "$dir/$s.json"
  done
  rm -rf "$dir"
}

printf 'BASE_URL=%s\nSID=%s\nRUSH=%s\n' "$BASE_URL" "$SID" "$RUSH"
