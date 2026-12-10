"""Live end-to-end nights whose rule texts are NOT in the fixtures: every rule goes through the real
LLM compiler of the running service. Expected answers are worked out by hand from the spec.

  python -m tests.live.live_nights --base-url http://localhost:8000

Needs a running service with OPENAI_API_KEY and NW_MODEL set. Costs a few LLM calls the first time;
later runs hit the service's compile cache.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import sys
from pathlib import Path

import httpx

from tests.replay.replay import replay
from tests.unit.helpers import customer, env, ruleset, salary, start, transfer, verdict

ROOT = Path(__file__).resolve().parents[2]
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def money(decision, reasons, matched, balance, facts, actions=None) -> dict:
    return {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
            "actions": actions or [], "balance_after": balance, "facts": facts}


def d(ev: dict, body: dict, status: int = 200) -> dict:
    return {"event": ev, "wave": "seq", "status": status, "body": body}


# ---- Night A: Night 0 with every rule said in new words (answers must not change) ----------------

REWORDED = {
    ("R-1", "R-ATO-02"): (
        "When the customer's SIM was swapped 60 minutes ago or less, the payment is a transfer to a payee this "
        "customer has never paid before, and on top of that either the amount is at least 50000 Taka or the account "
        "already made 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the "
        "10 minutes before this one, decline it as an account takeover, freeze the account, and don't check any "
        "further rules."),
    ("R-2", "R-ATO-02"): (
        "Decline it as an account takeover, freeze the account and don't check any further rules if all of these "
        "are true: the customer's latest SIM swap was 60 minutes ago or less; this is a transfer to a payee the "
        "customer has never paid before; and either the amount is 50000 Taka or more or the account already sent "
        "at least 1 outgoing payment (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes "
        "before this one."),
    ("R-2", "R-ATO-03"): (
        "Hold it for the analysts as an account takeover and keep checking the rest when both of these hold: the "
        "customer failed to log in 2 or more times in the 45 minutes before this event, and the customer's latest "
        "SIM swap was 60 minutes ago or less."),
}


def night_reworded() -> dict:
    night = copy.deepcopy(json.loads((ROOT / "tests/fixtures/night_0.json").read_text(encoding="utf-8")))
    for delivery in night["deliveries"]:
        ev = delivery["event"]
        rules = ev.get("rules") or (ev.get("config") or {}).get("rules")
        if rules:
            for rule in rules["rules"]:
                rule["text"] = REWORDED[(rules["version"], rule["id"])]
    return night


# ---- Night B: seven new rules, verdicts, freeze, card testing, memo, rules update ------------------

R1 = ruleset(
    ("R-BIG", 10, "If the amount is 70000 Taka or more, decline it as an account takeover, freeze the account, "
                  "and don't check any further rules."),
    ("R-FRAUDPAYEE", 20, "If it's a transfer to a payee the bank's analysts have confirmed as a fraudster, decline "
                         "it as mule activity, and don't check any further rules."),
    ("R-RISK", 30, "If the customer's risk score is more than 80, decline it as an account takeover, and don't "
                   "check any further rules."),
    ("R-CARDTEST", 40, "If there were 3 or more card payments with the same card in the 10 minutes before this one, "
                       "hold it for the analysts as card testing, and keep checking the rest."),
    ("R-MEMO", 50, 'If the memo contains any of these, ignoring case: "lottery", "prize", hold it for the analysts '
                   'as a social engineering scam, and keep checking the rest.'),
)
R2 = ruleset(
    ("R-NEWDEV", 10, "If the customer's last device change was 30 minutes ago or less and the amount is more than "
                     "1000 Taka, hold it for the analysts as an account takeover, and keep checking the rest."),
    ("R-DORMANT", 5, "If the customer was last active 365 days ago or more before tonight, decline it as a dormant "
                     "reactivation, and keep checking the rest."),
)
R2["version"] = "T2"


def night_mixed() -> dict:
    sid = "LIVE-B"
    c2 = {**customer("C-2"), "last_active_days": 400}

    def card_ev(seq, minute, amount):
        return env(sid, seq, "CARD_TXN", minute, customer=c2, account_id="A-2", amount=amount, card_id="K-9",
                   merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="ONLINE")

    r1_facts = lambda fraud, cards: {"counterparty.confirmed_fraud": fraud, "f.card_count_10m": cards}  # noqa: E731
    deliveries = [
        d(start(sid, rules=R1), ACK),
        # 22:35 memo hit -> HOLD (reserve 1000); card count missing on a transfer -> null
        d(transfer(sid, 2, 5, 1000, payee="X-1", memo="You WON the Lottery!"),
          money("HOLD", ["SOCIAL_ENGINEERING_SCAM"], ["R-MEMO"], 99000, r1_facts(False, None))),
        # FRAUD verdict: release the hold and mark X-1 as a confirmed fraudster
        d(verdict(sid, 3, 10, 2, "FRAUD"), ACK),
        d(transfer(sid, 4, 15, 500, payee="X-1"),
          money("DECLINE", ["MULE_ACTIVITY"], ["R-FRAUDPAYEE"], 100000, r1_facts(True, None))),
        # card testing on A-2: earlier card payments with the same card in 10 minutes: 0, 1, 2, 3
        d(card_ev(5, 16, 50), money("APPROVE", ["NONE"], [], 49950, r1_facts(None, 0))),
        d(card_ev(6, 17, 60), money("APPROVE", ["NONE"], [], 49890, r1_facts(None, 1))),
        d(card_ev(7, 18, 70), money("APPROVE", ["NONE"], [], 49820, r1_facts(None, 2))),
        d(card_ev(8, 19, 80), money("HOLD", ["CARD_TESTING"], ["R-CARDTEST"], 49740, r1_facts(None, 3))),
        # step 3: available 49740 < 80000 -> no rule engine, facts {}
        d(transfer(sid, 9, 20, 80000, payee="X-2", account="A-2", cust=c2),
          money("DECLINE", ["INSUFFICIENT_FUNDS"], [], 49740, {})),
        # big transfer -> DECLINE + FREEZE (R-RISK never matches: undefined concept)
        d(transfer(sid, 10, 25, 75000, payee="X-3"),
          money("DECLINE", ["ACCOUNT_TAKEOVER"], ["R-BIG"], 100000, r1_facts(False, None),
                [{"type": "FREEZE", "account_id": "A-1"}])),
        d(salary(sid, 11, 30, 5000), money("APPROVE", ["NONE"], [], 105000, {})),
        d(transfer(sid, 12, 31, 10, payee="X-4"), money("DECLINE", ["ACCOUNT_FROZEN"], [], 105000, {})),
        d(env(sid, 13, "RULES_UPDATE", 35, rules=R2), ACK),
        d(env(sid, 14, "DEVICE_CHANGE", 40, customer=c2, old_device_id="D-1", new_device_id="D-9"), ACK),
        # R-DORMANT (prio 5) DECLINE + R-NEWDEV (10 min since device change, 2000 > 1000) HOLD -> DECLINE wins
        d(transfer(sid, 15, 50, 2000, payee="X-5", account="A-2", cust=c2),
          money("DECLINE", ["DORMANT_REACTIVATION", "ACCOUNT_TAKEOVER"], ["R-DORMANT", "R-NEWDEV"], 49740,
                {"f.mins_since_device_change": 10})),
        d(env(sid, 16, "SESSION_END", 60), ACK),
    ]
    return {"night": "live-mixed", "waves": [], "deliveries": deliveries}


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://localhost:8000")
    args = parser.parse_args()
    failed = 0
    async with httpx.AsyncClient(base_url=args.base_url, timeout=15.0) as client:
        for name, night in (("A: Night 0 reworded", night_reworded()), ("B: mixed, 7 new rules", night_mixed())):
            report = await replay(night, client)
            print(f"== {name}")
            print(report.render())
            money_ms = [(r.seq, r.type, round(r.ms)) for r in report.results
                        if r.type in ("TRANSFER", "CARD_TXN", "MFS_CASHOUT", "BILL_PAY")]
            print("money event latency (seq, type, ms):", money_ms)
            failed += report.failed
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
