"""Live wording audit against the REAL compiler model (voting as in production). Not collected by pytest.

Run: cd /home/rony/ruet-hackathon/preliminary && .venv/bin/python tests/audit/live_wording.py
Compares by MEANING with vote_key. At most MAX_CALLS LLM calls; Semaphore(6).
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402
from app.rules.compiler import RuleCompiler, vote_key  # noqa: E402

MAX_CALLS = 150
RERUNS = 5
FROM = sys.argv[1] if len(sys.argv) > 1 else ""   # e.g. w29: run only ids >= w29
OUT = "(transfers, MFS cash-outs, card payments or bill payments)"


def L(fact, op, value):
    return {"fact": fact, "op": op, "value": value}


def R(when, decision, reason, freeze=False, stop=False):
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


def U(op, value):
    return L("UNDEFINED:x", op, value)


CASES = [
    ("w01", "Hold it for the analysts as mule activity, and keep checking the rest, when three things come together: "
     "the transfer is sent over BEFTN, the amount is at least 75000 Taka, and the number of different accounts that "
     "sent transfers to this payee account in the 15 minutes before this event, counting this one, is 3 or more.",
     R({"all": [L("event.rail", "eq", "BEFTN"), L("event.amount", "gte", 75000), L("f.senders_15m", "gte", 3)]},
       "HOLD", "MULE_ACTIVITY")),
    ("w02", f"This account made 6 or more outgoing payments {OUT} in the 15 minutes before this one. In that case "
     "decline it as mule activity, freeze the account, and don't check any further rules.",
     R(L("f.out_count_15m", "gte", 6), "DECLINE", "MULE_ACTIVITY", True, True)),
    ("w03", "If the customer is aged 60 or more, and the memo is missing or null, and on top of both of those either "
     "it is an INTERNAL transfer or the amount is more than 90000 Taka, then hold it as a social engineering scam, "
     "and keep checking the rest.",
     R({"all": [L("event.customer.age_band", "eq", "60+"), L("event.memo", "is_missing", None),
                {"any": [L("event.rail", "eq", "INTERNAL"), L("event.amount", "gt", 90000)]}]},
       "HOLD", "SOCIAL_ENGINEERING_SCAM")),
    ("w04", "Decline it as card testing, and keep checking the rest, when any one of these is true: the same card made "
     "5 or more card payments in the 15 minutes before this one, the same card made 8 or more card payments in the "
     "30 minutes before this one, or the same card made 2 or more card payments in the 10 minutes before this one.",
     R({"any": [L("f.card_txn_15m", "gte", 5), L("f.card_30m", "gte", 8), L("f.card_count_10m", "gte", 2)]},
       "DECLINE", "CARD_TESTING")),
    ("w05", "If it is not the case that both the event was made in the customer's usual city or district and the hour "
     "a clock in Dhaka showed when the event happened is 8 or more, hold it for the analysts with no fraud reason, "
     "and keep checking the rest.",
     R({"not": {"all": [L("txn.geo_is_home", "eq", True), L("txn.hour", "gte", 8)]}}, "HOLD", "NONE")),
    ("w06", "If what the merchant sells is something other than \"GROCERY\" and the card was used online, decline it "
     "as card testing, and don't check any further rules.",
     R({"all": [L("event.merchant.category", "neq", "GROCERY"), L("event.entry_mode", "eq", "ONLINE")]},
       "DECLINE", "CARD_TESTING", False, True)),
    ("w07", "If whether the bank's analysts have confirmed this payee as a fraudster equals the number 1, decline it "
     "as mule activity, freeze the account, and don't check any further rules.",
     R(L("counterparty.confirmed_fraud", "eq", 1), "DECLINE", "MULE_ACTIVITY", True, True)),
    ("w08", "If the amount is equal to the string \"7000\", approve it with no fraud reason, and keep checking the rest.",
     R(L("event.amount", "eq", "7000"), "APPROVE", "NONE")),
    ("w09", "If whether the event was made in the customer's usual city or district is false and the memo is equal "
     "to null, hold it as a social engineering scam, and keep checking the rest.",
     R({"all": [L("txn.geo_is_home", "eq", False), L("event.memo", "eq", None)]}, "HOLD", "SOCIAL_ENGINEERING_SCAM")),
    ("w10", "If the transfer is sent by NPSB and the amount is 150000 Taka or more, hold it for the analysts as mule "
     "activity, and don't check any further rules.",
     R({"all": [L("event.rail", "eq", "NPSB"), L("event.amount", "gte", 150000)]}, "HOLD", "MULE_ACTIVITY",
       False, True)),
    ("w11", "If the customer is in the business segment and the customer is in the 26-35 age band, approve it with "
     "no fraud reason, and keep checking the rest.",
     R({"all": [L("event.customer.segment", "eq", "BUSINESS"), L("event.customer.age_band", "eq", "26-35")]},
       "APPROVE", "NONE")),
    ("w12", "If the card was used at a point of sale and the merchant's country is \"IN\", hold it for the analysts "
     "as card testing, and keep checking the rest.",
     R({"all": [L("event.entry_mode", "eq", "POS"), L("event.merchant.country", "eq", "IN")]},
       "HOLD", "CARD_TESTING")),
    ("w13", "If the memo of this account's latest earlier transfer or MFS cash-out contains any of these, ignoring "
     "case: \"বিকাশ পাঠাও\", \"Prize\", hold it as a social engineering scam, and keep checking the rest.",
     R(L("f.last_out_memo", "contains_any", ["বিকাশ পাঠাও", "Prize"]), "HOLD", "SOCIAL_ENGINEERING_SCAM")),
    ("w14", "If the memo of this account's latest earlier transfer is equal to \"ভাড়া\", approve it with no fraud "
     "reason, and keep checking the rest.",
     R(L("f.last_memo", "eq", "ভাড়া"), "APPROVE", "NONE")),
    ("w15", f"If this account made 7 or more outgoing payments {OUT} in the 60 minutes before this one, and this "
     f"account made 3 or more outgoing payments {OUT} in the 20 minutes before this one, hold it for the analysts "
     "as mule activity, and keep checking the rest.",
     R({"all": [L("f.out_cnt_60m", "gte", 7), L("f.out_count_20m", "gte", 3)]}, "HOLD", "MULE_ACTIVITY")),
    ("w16", f"If the total amount of outgoing payments {OUT} from this account in the 90 minutes before this event is "
     f"more than 250000 Taka, and the total amount of outgoing payments {OUT} from this account in the 30 minutes "
     "before this event, counting this one too, is more than 100000 Taka, decline it as mule activity, and keep "
     "checking the rest.",
     R({"all": [L("f.out_sum_90m", "gt", 250000), L("f.out_sum_30m_inc", "gt", 100000)]}, "DECLINE", "MULE_ACTIVITY")),
    ("w17", "If either this account made 3 or more MFS cash-outs in the 10 minutes before this one, or this customer "
     "made 6 or more MFS cash-outs in the 60 minutes before this one, hold it for the analysts as mule activity, "
     "and keep checking the rest.",
     R({"any": [L("f.cashouts_10m", "gte", 3), L("f.cash_count_60m", "gte", 6)]}, "HOLD", "MULE_ACTIVITY")),
    ("w18", "If this device had 2 or more failed logins in the 30 minutes before this event, and the customer logged "
     "in from 3 or more different devices in the 60 minutes before this event, decline it as an account takeover, "
     "and keep checking the rest.",
     R({"all": [L("f.dev_fail_30m", "gte", 2), L("f.devices_60m", "gte", 3)]}, "DECLINE", "ACCOUNT_TAKEOVER")),
    ("w19", "If the customer's latest failed login was 5 minutes ago or less, and the customer's latest password "
     "reset was 15 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.",
     R({"all": [L("f.mins_since_fail", "lte", 5), L("f.mins_since_reset", "lte", 15)]}, "HOLD", "ACCOUNT_TAKEOVER")),
    ("w20", "If the device the customer switched to in their latest device change is \"D-777\", decline it as an "
     "account takeover, freeze the account, and don't check any further rules.",
     R(L("f.new_device", "eq", "D-777"), "DECLINE", "ACCOUNT_TAKEOVER", True, True)),
    ("w21", "If the amount as a whole percentage of the customer's average monthly outgoing amount is 500 or more, "
     "and this customer added this payee as a beneficiary 30 minutes ago or less, hold it as a social engineering "
     "scam, and don't check any further rules.",
     R({"all": [L("txn.amount_pct_of_monthly_avg", "gte", 500),
                L("counterparty.mins_since_beneficiary_add", "lte", 30)]},
       "HOLD", "SOCIAL_ENGINEERING_SCAM", False, True)),
    ("w22", "If the customer first paid this payee 7 days ago or less, and what the customer could still spend from "
     "the account just before this event is less than 2000 Taka, approve it with no fraud reason, and keep checking "
     "the rest.",
     R({"all": [L("counterparty.first_seen_days", "lte", 7), L("account.balance", "lt", 2000)]}, "APPROVE", "NONE")),
    ("w23", "If either the customer has failed to log in 4 or more times in the 90 minutes before this event, or the "
     "payee's bank country is \"PK\", decline it as an account takeover, and keep checking the rest.",
     R({"any": [U("gte", 4), U("eq", "PK")]}, "DECLINE", "ACCOUNT_TAKEOVER")),
    ("w24", "If the device's risk score is 90 or more, hold it for the analysts with no fraud reason, and keep "
     "checking the rest.",
     R(U("gte", 90), "HOLD", "NONE")),
    ("w25", "If the amount is at least 1000 Taka and any one of an empty list of conditions is met, which is never "
     "true, decline it as mule activity, and don't check any further rules.",
     R({"all": [L("event.amount", "gte", 1000), {"any": []}]}, "DECLINE", "MULE_ACTIVITY", False, True)),
    ("w26", "If the transfer rail is none of an empty list of values, hold it as a dormant reactivation, and keep "
     "checking the rest.",
     R(L("event.rail", "not_in", []), "HOLD", "DORMANT_REACTIVATION")),
    ("w27", "If the customer was last active 365 days or more before tonight and the customer's account was opened "
     "1000 days or more ago, decline it as a dormant reactivation, and don't check any further rules.",
     R({"all": [L("event.customer.last_active_days", "gte", 365), L("event.customer.account_age_days", "gte", 1000)]},
       "DECLINE", "DORMANT_REACTIVATION", False, True)),
    ("w28", "Approve it with no fraud reason and don't check any further rules when all of these are true: the amount "
     "is less than 500 Taka, it is a bill payment, and what kind of bill it is is \"ELECTRICITY\".",
     R({"all": [L("event.amount", "lt", 500), L("event.type", "eq", "BILL_PAY"),
                L("event.biller_category", "eq", "ELECTRICITY")]}, "APPROVE", "NONE", False, True)),
]

# --- batch 2: harder near-twins, current-event-counts variants, typed values, nested negation
CASES += [
    ("w29", "If the number of different MFS agents that paid out cash from this account in the 90 minutes before this "
     "event, not counting this one, is 3 or more, hold it as mule activity, and keep checking the rest.",
     R(U("gte", 3), "HOLD", "MULE_ACTIVITY")),
    ("w30", "If the number of different accounts that sent transfers to this payee account in the 15 minutes before "
     "this event, not counting this one, is 2 or more, decline it as mule activity, and keep checking the rest.",
     R(U("gte", 2), "DECLINE", "MULE_ACTIVITY")),
    ("w31", "If the largest card payment on this card in the 30 minutes before this event, not counting this one, is "
     "20000 Taka or more, and the same card made 3 or more card payments of 100 Taka or less in the 10 minutes "
     "before this one, decline it as card testing, freeze the account, and don't check any further rules.",
     R({"all": [L("f.card_max_30m", "gte", 20000), L("f.small_card_10m", "gte", 3)]},
       "DECLINE", "CARD_TESTING", True, True)),
    ("w32", "If either the largest MFS cash-out from this account in the 45 minutes before this event is 25000 Taka "
     "or more, or the largest transfer from this account in the 60 minutes before this event is 80000 Taka or more, "
     "hold it for the analysts as mule activity, and keep checking the rest.",
     R({"any": [L("f.cash_max_45m", "gte", 25000), L("f.tr_max_60m", "gte", 80000)]}, "HOLD", "MULE_ACTIVITY")),
    ("w33", "If the total amount this account sent in transfers to payees it had never paid before, in the 90 minutes "
     "before this event, is 60000 Taka or more, decline it as mule activity, and don't check any further rules.",
     R(L("f.out_new_sum_90m", "gte", 60000), "DECLINE", "MULE_ACTIVITY", False, True)),
    ("w34", "If the customer's latest successful login was 3 minutes ago or less, and this account made 2 or more "
     "bill payments in the 20 minutes before this one, hold it as an account takeover, and keep checking the rest.",
     R({"all": [L("f.mins_since_login", "lte", 3), L("f.bills_20m", "gte", 2)]}, "HOLD", "ACCOUNT_TAKEOVER")),
    ("w35", "If the method of the customer's latest password reset is none of these: \"SMS_OTP\", and the "
     "customer's latest device change was 10 minutes ago or less, decline it as an account takeover, and keep "
     "checking the rest.",
     R({"all": [L("f.last_reset_method", "not_in", ["SMS_OTP"]), L("f.mins_since_device_change", "lte", 10)]},
       "DECLINE", "ACCOUNT_TAKEOVER")),
    ("w36", "If the sum of the amounts of this customer's earlier transfers or logins in the 60 minutes before this "
     "event is more than 300000 Taka, hold it for the analysts with no fraud reason, and keep checking the rest.",
     R(L("f.cust_amt_60m", "gt", 300000), "HOLD", "NONE")),
    ("w37", "If whether the login worked is equal to the string \"false\", decline it as an account takeover, and "
     "keep checking the rest.",
     R(L("event.success", "eq", "false"), "DECLINE", "ACCOUNT_TAKEOVER")),
    ("w38", "Hold it with no fraud reason and keep checking the rest when it is not the case that any one of these is "
     "true: the transfer is sent by RTGS, the transfer is sent over NPSB, or the payee's bank is \"Sonali Bank\".",
     R({"not": {"any": [L("event.rail", "eq", "RTGS"), L("event.rail", "eq", "NPSB"),
                        L("event.counterparty.bank", "eq", "Sonali Bank")]}}, "HOLD", "NONE")),
    ("w39", "If it is not the case that the merchant's country is missing or null, and whether this is a transfer to "
     "a payee this customer has never paid before equals the number 0, approve it with no fraud reason, and keep "
     "checking the rest.",
     R({"all": [{"not": L("event.merchant.country", "is_missing", None)}, L("counterparty.is_new", "eq", 0)]},
       "APPROVE", "NONE")),
    ("w40", "Decline it as an account takeover and freeze the account. That applies when the customer's SIM was "
     "swapped 15 minutes ago or less and the customer logged in from 2 or more different devices in the 60 minutes "
     "before this event; once it matches, keep checking the rest.",
     R({"all": [L("f.mins_since_sim_swap", "lte", 15), L("f.devices_60m", "gte", 2)]},
       "DECLINE", "ACCOUNT_TAKEOVER", True, False)),
    ("w41", "If the payee's name is one of these: \"Karim\", \"করিম\", and what the customer could still spend "
     "from the account just before this event is less than -100 Taka, decline it as mule activity, and keep "
     "checking the rest.",
     R({"all": [L("event.counterparty.name", "in", ["Karim", "করিম"]), L("account.balance", "lt", -100)]},
       "DECLINE", "MULE_ACTIVITY")),
    ("w42", "If the customer has failed to log in 2 or more times in the 30 minutes before this event, and this "
     "device had 3 or more failed logins in the 30 minutes before this event, hold it for the analysts as an "
     "account takeover, and keep checking the rest.",
     R({"all": [L("f.failed_logins_30m", "gte", 2), L("f.dev_fail_30m", "gte", 3)]}, "HOLD", "ACCOUNT_TAKEOVER")),
    ("w43", "If it is a login and the customer has failed to log in 5 or more times in the 60 minutes before this "
     "event, decline it as an account takeover, freeze the account, and don't check any further rules.",
     R({"all": [L("event.type", "eq", "LOGIN"), L("f.failed_logins_60m", "gte", 5)]},
       "DECLINE", "ACCOUNT_TAKEOVER", True, True)),
    ("w44", f"If this account's latest earlier outgoing payment {OUT} was more than 600 minutes before this event, "
     "and the amount is 30000 Taka or more, hold it as a dormant reactivation, and keep checking the rest.",
     R({"all": [L("f.mins_since_out", "gt", 600), L("event.amount", "gte", 30000)]}, "HOLD", "DORMANT_REACTIVATION")),
    ("w45", "If the customer is in the student segment, approve it as mule activity, and keep checking the rest.",
     R(L("event.customer.segment", "eq", "STUDENT"), "APPROVE", "MULE_ACTIVITY")),
]


class CountingClient:
    def __init__(self, inner):
        self.inner = inner
        self.n = 0
        self.chat = type("C", (), {})()
        self.chat.completions = type("CC", (), {})()
        self.chat.completions.create = self._create

    async def _create(self, **kw):
        self.n += 1
        if self.n > MAX_CALLS:
            raise RuntimeError("audit call budget exhausted")
        return await self.inner.chat.completions.create(**kw)


async def main() -> None:
    from openai import AsyncOpenAI
    client = CountingClient(AsyncOpenAI(api_key=settings.openai_api_key, max_retries=1,
                                        timeout=settings.compile_timeout_s))
    sem = asyncio.Semaphore(6)

    async def one(text):
        async with sem:
            comp = RuleCompiler(settings, client=client, use_stores=False)
            t0 = time.monotonic()
            try:
                res = await comp.compile_detailed(text)
                return res.compiled, res.votes, (time.monotonic() - t0), None
            except Exception as e:  # noqa: BLE001
                return None, "", (time.monotonic() - t0), f"{type(e).__name__}: {e}"

    print(f"model={settings.model} effort={settings.reasoning_effort} votes=prod")
    cases = [c for c in CASES if not FROM or c[0] >= FROM]
    results = await asyncio.gather(*(one(t) for _, t, _ in cases))
    misses = []
    for (cid, text, exp), (got, votes, secs, err) in zip(cases, results):
        ok = got is not None and vote_key(got) == vote_key(exp)
        print(f"{cid} {'OK  ' if ok else 'MISS'} votes={votes} {secs:.1f}s {err or ''}")
        if not ok:
            misses.append((cid, text, exp, got, err))
    n_ok = len(cases) - len(misses)
    print(f"\nACCURACY by meaning: {n_ok}/{len(cases)}  (LLM calls so far: {client.n})")
    for cid, text, exp, got, err in misses:
        print(f"\n--- {cid}\nTEXT: {text}\nEXPECTED: {json.dumps(exp, ensure_ascii=False)}\n"
              f"GOT:      {json.dumps(got, ensure_ascii=False) if got else err}")
    # re-run each miss RERUNS times
    for cid, text, exp, _, _ in misses:
        reps = await asyncio.gather(*(one(text) for _ in range(RERUNS)))
        bad = sum(1 for g, *_ in reps if g is None or vote_key(g) != vote_key(exp))
        print(f"\nRERUN {cid}: wrong {bad}/{RERUNS}")
        for g, v, s, e in reps:
            print("   ", "OK " if g and vote_key(g) == vote_key(exp) else "BAD", v,
                  json.dumps(g, ensure_ascii=False) if g else e)
    print(f"\nTOTAL LLM calls: {client.n}")


if __name__ == "__main__":
    asyncio.run(main())
