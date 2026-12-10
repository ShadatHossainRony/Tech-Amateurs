"""Ledger and pipeline flows: holds, verdicts, capacity, freeze, INTERNAL, confirmed fraud (PS §10)."""

import pytest

from tests.unit.helpers import LEAF, compiled, post, ruleset, salary, start, transfer, verdict

HOLD_ALL = "TEST: hold everything as an account takeover"
DECLINE_BIG = "TEST: decline 50000 or more as an account takeover and freeze"
DECLINE_FRAUD_PAYEE = "TEST: decline payees confirmed as fraudsters as mule activity"


@pytest.fixture(autouse=True)
def rules(compiler):
    compiler.register(HOLD_ALL, compiled({"all": []}, "HOLD", "ACCOUNT_TAKEOVER"))
    compiler.register(DECLINE_BIG, compiled(LEAF("event.amount", "gte", 50000), "DECLINE", "ACCOUNT_TAKEOVER",
                                            freeze=True, stop=True))
    compiler.register(DECLINE_FRAUD_PAYEE, compiled(LEAF("counterparty.confirmed_fraud", "eq", True),
                                                    "DECLINE", "MULE_ACTIVITY", stop=True))


async def test_hold_reserves_then_fraud_releases_and_legit_captures(client):
    await post(client, start("L1", rules=ruleset(("R1", 10, HOLD_ALL))))
    held = await post(client, transfer("L1", 2, 1, 10000))
    assert held[1]["decision"] == "HOLD" and held[1]["balance_after"] == 90000
    await post(client, transfer("L1", 3, 2, 5000))                         # held too: 85000
    await post(client, verdict("L1", 4, 3, 2, "FRAUD"))                    # released: 95000
    await post(client, verdict("L1", 5, 4, 3, "LEGIT"))                    # captured: stays 95000
    await post(client, verdict("L1", 6, 5, 2, "LEGIT"))                    # already resolved: no effect
    status, body = await post(client, salary("L1", 7, 6, 1))
    assert body["balance_after"] == 95001


async def test_internal_transfer_credits_receiver_now_or_on_legit(client):
    await post(client, start("L2"))
    await post(client, transfer("L2", 2, 1, 1000, rail="INTERNAL", payee="A-2"))
    _, body = await post(client, salary("L2", 3, 2, 1, account="A-2"))
    assert body["balance_after"] == 51001                                  # credited immediately

    await post(client, start("L3", rules=ruleset(("R1", 10, HOLD_ALL))))
    await post(client, transfer("L3", 2, 1, 1000, rail="INTERNAL", payee="A-2"))
    _, before = await post(client, salary("L3", 3, 2, 1, account="A-2"))
    assert before["balance_after"] == 50001                                # held: not yet
    await post(client, verdict("L3", 4, 3, 2, "LEGIT"))
    _, after = await post(client, salary("L3", 5, 4, 1, account="A-2"))
    assert after["balance_after"] == 51002


async def test_hold_capacity_per_dhaka_hour(client):
    await post(client, start("L4", rules=ruleset(("R1", 10, HOLD_ALL)), capacity=2))
    r = [await post(client, transfer("L4", s, s, 100)) for s in (2, 3, 4)]  # 22:32..22:34
    assert [x[1]["decision"] for x in r] == ["HOLD", "HOLD", "APPROVE"]
    assert r[2][1]["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"] and r[2][1]["matched_rules"] == ["R1"]
    assert r[2][1]["balance_after"] == 99700                               # approved = debited
    nxt = await post(client, transfer("L4", 5, 31, 100))                   # 23:01, new hour
    assert nxt[1]["decision"] == "HOLD"


async def test_freeze_then_frozen_decline_and_credit_still_lands(client):
    await post(client, start("L5", rules=ruleset(("R1", 10, DECLINE_BIG), ("R2", 20, HOLD_ALL))))
    _, big = await post(client, transfer("L5", 2, 1, 60000))
    assert big["decision"] == "DECLINE" and big["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert big["matched_rules"] == ["R1"] and big["balance_after"] == 100000   # stop: R2 not evaluated
    _, small = await post(client, transfer("L5", 3, 2, 10))
    assert small["reason_codes"] == ["ACCOUNT_FROZEN"] and small["matched_rules"] == [] and small["actions"] == []
    _, credit = await post(client, salary("L5", 4, 3, 500))
    assert credit["decision"] == "APPROVE" and credit["balance_after"] == 100500


async def test_insufficient_funds_counts_reserved_holds(client):
    await post(client, start("L6", accounts=[("A-1", "C-1", 1000)], rules=ruleset(("R1", 10, HOLD_ALL))))
    await post(client, transfer("L6", 2, 1, 800))
    _, body = await post(client, transfer("L6", 3, 2, 300))
    assert body["reason_codes"] == ["INSUFFICIENT_FUNDS"] and body["balance_after"] == 200


async def test_fraud_verdict_marks_payee_whatever_the_decision(client):
    await post(client, start("L7", accounts=[("A-1", "C-1", 100)], rules=ruleset(("R1", 10, DECLINE_FRAUD_PAYEE))))
    _, first = await post(client, transfer("L7", 2, 1, 5000, payee="X-BAD"))   # insufficient funds
    assert first["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    await post(client, verdict("L7", 3, 2, 2, "FRAUD"))
    _, second = await post(client, transfer("L7", 4, 3, 10, payee="X-BAD"))
    assert second["decision"] == "DECLINE" and second["reason_codes"] == ["MULE_ACTIVITY"]
    assert second["facts"] == {"counterparty.confirmed_fraud": True}


async def test_money_in_response_shape(client):
    await post(client, start("L8"))
    status, body = await post(client, salary("L8", 2, 1, 2500))
    assert status == 200
    assert {k: body[k] for k in ("decision", "reason_codes", "matched_rules", "actions", "balance_after")} == \
        {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [], "balance_after": 102500}


async def test_disabled_rules_are_skipped_and_facts_exclude_event_fields(client):
    rs = ruleset(("R1", 10, DECLINE_BIG))
    rs["rules"][0]["enabled"] = False
    await post(client, start("L9", rules=rs))
    _, body = await post(client, transfer("L9", 2, 1, 60000))
    assert body["decision"] == "APPROVE" and body["facts"] == {}
    await post(client, start("L10", rules=ruleset(("R1", 10, DECLINE_BIG))))
    _, body = await post(client, transfer("L10", 2, 1, 10))
    assert body["facts"] == {}                                             # event.amount is never echoed
