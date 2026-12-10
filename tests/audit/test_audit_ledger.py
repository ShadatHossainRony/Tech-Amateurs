"""Adversarial audit: ledger and bank mechanics (PS §10), checked against an independent reference model.

The model below re-implements PS §10 from the text only (no production imports beyond test helpers).
Every response's decision / reason_codes / matched_rules / actions / balance_after is compared.
"""

from __future__ import annotations

import asyncio

import pytest

from tests.unit.helpers import (
    LEAF, card, cashout, compiled, customer, env, post, ruleset, salary, start, transfer, verdict,
)

MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
SEV = {"APPROVE": 1, "HOLD": 2, "DECLINE": 3}
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}

# rule text -> (compiled, python predicate(ev, model))
HOLD_ALL = "AUD: hold everything"
HOLD_GE_1000 = "AUD: hold 1000 or more"
DECL_FRZ_50K = "AUD: decline 50000 or more and freeze"
DECL_FRZ_40K = "AUD: decline 40000 or more and freeze (second)"
DECL_70K = "AUD: decline 70000 or more, no freeze"
DECL_FRAUD_PAYEE = "AUD: decline confirmed fraud payees"
HOLD_FRZ_FLAG = "AUD: hold 30000 or more with a freeze flag"
STOP_APPROVE_SMALL = "AUD: approve under 10 and stop"
DECL_70K_STOP = "AUD: decline 70000 or more, no freeze, stop"

RULES = {
    HOLD_ALL: (compiled({"all": []}, "HOLD", "ACCOUNT_TAKEOVER"), lambda e, m: True),
    HOLD_GE_1000: (compiled(LEAF("event.amount", "gte", 1000), "HOLD", "SOCIAL_ENGINEERING_SCAM"),
                   lambda e, m: e["amount"] >= 1000),
    DECL_FRZ_50K: (compiled(LEAF("event.amount", "gte", 50000), "DECLINE", "ACCOUNT_TAKEOVER", freeze=True),
                   lambda e, m: e["amount"] >= 50000),
    DECL_FRZ_40K: (compiled(LEAF("event.amount", "gte", 40000), "DECLINE", "MULE_ACTIVITY", freeze=True),
                   lambda e, m: e["amount"] >= 40000),
    DECL_70K: (compiled(LEAF("event.amount", "gte", 70000), "DECLINE", "CARD_TESTING"),
               lambda e, m: e["amount"] >= 70000),
    DECL_FRAUD_PAYEE: (compiled(LEAF("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY"),
                       lambda e, m: e["type"] == "TRANSFER" and e["counterparty"]["account_id"] in m.fraud),
    HOLD_FRZ_FLAG: (compiled(LEAF("event.amount", "gte", 30000), "HOLD", "ACCOUNT_TAKEOVER", freeze=True),
                    lambda e, m: e["amount"] >= 30000),
    STOP_APPROVE_SMALL: (compiled(LEAF("event.amount", "lt", 10), "APPROVE", "NONE", stop=True),
                         lambda e, m: e["amount"] < 10),
    DECL_70K_STOP: (compiled(LEAF("event.amount", "gte", 70000), "DECLINE", "CARD_TESTING", stop=True),
                    lambda e, m: e["amount"] >= 70000),
}


@pytest.fixture(autouse=True)
def _register(compiler):
    for text, (comp, _) in RULES.items():
        compiler.register(text, comp)


# ---------------------------------------------------------------- reference model (PS §10 only)

class Model:
    def __init__(self, start_ev: dict):
        cfg = start_ev["config"]
        self.bal = {a["account_id"]: a["balance"] for a in cfg["accounts"]}
        self.cap = cfg["hold_capacity_per_hour"]
        self.frozen: set[str] = set()
        self.holds: dict[int, list] = {}          # seq -> [acct, amount, internal_to, open]
        self.used: dict[str, int] = {}            # 'YYYY-MM-DDTHH' (Dhaka) -> holds taken
        self.fraud: set[str] = set()
        self.seen: dict[int, tuple[dict, str]] = {}
        self.stored: dict[int, dict] = {1: ACK}
        self.set_rules(cfg["rules"])

    def set_rules(self, rs: dict) -> None:
        self.default = (rs["default"]["decision"], rs["default"]["reason"])
        self.rules = sorted([r for r in rs["rules"] if r["enabled"]], key=lambda r: (r["priority"], r["id"]))

    def apply(self, ev: dict) -> dict:
        seq = ev["seq"]
        if seq in self.stored:
            return self.stored[seq]
        typ = ev["type"]
        if typ in MONEY_IN:
            self.bal[ev["account_id"]] += ev["amount"]
            body = self._money("APPROVE", ["NONE"], [], [], ev["account_id"])
        elif typ in MONEY_OUT:
            body = self._out(ev)
        else:
            if typ == "RULES_UPDATE":
                self.set_rules(ev["rules"])
            elif typ == "ANALYST_VERDICT":
                self._verdict(ev)
            body = dict(ACK)
        self.seen[seq] = (ev, body["decision"])
        self.stored[seq] = body
        return body

    def _money(self, d, rc, mr, act, acct):
        return {"decision": d, "reason_codes": rc, "matched_rules": mr, "actions": act,
                "balance_after": self.bal[acct], "_early": d == "DECLINE" and rc[0] in ("ACCOUNT_FROZEN", "INSUFFICIENT_FUNDS")}

    def _out(self, ev):
        a, amt = ev["account_id"], ev["amount"]
        if a in self.frozen:
            return self._money("DECLINE", ["ACCOUNT_FROZEN"], [], [], a)
        if self.bal[a] < amt:
            return self._money("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], a)
        matched = []
        for r in self.rules:
            comp, pred = RULES[r["text"]]
            if pred(ev, self):
                matched.append((r["id"], comp))
                if comp["stop"]:
                    break
        if not matched:
            dec, reasons = self.default[0], [self.default[1]]
        else:
            dec = max((c["then"]["decision"] for _, c in matched), key=SEV.get)
            reasons = []
            for _, c in matched:
                if c["then"]["reason"] != "NONE" and c["then"]["reason"] not in reasons:
                    reasons.append(c["then"]["reason"])
            reasons = reasons or ["NONE"]
        hk = ev["ts"][:13]
        if dec == "HOLD" and self.used.get(hk, 0) >= self.cap:
            dec, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
        actions = []
        if dec == "DECLINE" and any(c["then"]["decision"] == "DECLINE" and c["then"]["freeze"] for _, c in matched):
            actions = [{"type": "FREEZE", "account_id": a}]
        to = ev["counterparty"]["account_id"] if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL" else None
        if dec == "APPROVE":
            self.bal[a] -= amt
            if to:
                self.bal[to] += amt
        elif dec == "HOLD":
            self.bal[a] -= amt
            self.holds[ev["seq"]] = [a, amt, to, True]
            self.used[hk] = self.used.get(hk, 0) + 1
        if actions:
            self.frozen.add(a)
        return self._money(dec, reasons, [i for i, _ in matched], actions, a)

    def _verdict(self, ev):
        ref = ev["ref_seq"]
        if ref not in self.seen or ref >= ev["seq"]:
            return
        tev, dec = self.seen[ref]
        h = self.holds.get(ref)
        if dec == "HOLD" and h and h[3]:
            h[3] = False
            if ev["verdict"] == "FRAUD":
                self.bal[h[0]] += h[1]
            elif h[2]:
                self.bal[h[2]] += h[1]
        if ev["verdict"] == "FRAUD" and tev["type"] == "TRANSFER":
            self.fraud.add(tev["counterparty"]["account_id"])


def check(got: dict, exp: dict, label: str = "") -> None:
    for k in ("decision", "reason_codes", "matched_rules", "actions"):
        assert got.get(k) == exp[k], f"{label} {k}: got {got.get(k)!r} expected {exp[k]!r} (full {got})"
    if "balance_after" in exp:
        assert got.get("balance_after") == exp["balance_after"], \
            f"{label} balance_after: got {got.get('balance_after')} expected {exp['balance_after']} (full {got})"
    if exp.get("_early"):
        assert not got.get("facts"), f"{label} early decline must not carry facts: {got.get('facts')}"


class Night:
    """Drives the real service and the model side by side."""

    def __init__(self, client, sid, accounts=None, rules=None, capacity=5, gap_ms=1500):
        self.client, self.sid = client, sid
        self.start_ev = start(sid, accounts=accounts, rules=rules, capacity=capacity, gap_ms=gap_ms)
        self.model = Model(self.start_ev)
        self.seq = 1
        self.custs = {a: c for a, c, _ in (accounts or [("A-1", "C-1", 100000), ("A-2", "C-2", 50000)])}

    async def open(self):
        st, body = await post(self.client, self.start_ev)
        assert st == 200 and body == ACK

    def next(self):
        self.seq += 1
        return self.seq

    async def send(self, ev, label=""):
        st, got = await post(self.client, ev)
        assert st == 200, (label, st, got)
        exp = self.model.apply(ev)
        check(got, exp, label or f"seq {ev['seq']} {ev['type']}")
        return got

    # builders (seq auto-assigned) -------------------------------------------------------------
    def cust(self, acct):
        return customer(self.custs.get(acct, "C-1"))

    def tx(self, minute, amount, account="A-1", payee="X-9", rail="NPSB"):
        return transfer(self.sid, self.next(), minute, amount, payee=payee, rail=rail, account=account,
                        cust=self.cust(account))

    def sal(self, minute, amount, account="A-1"):
        return salary(self.sid, self.next(), minute, amount, account=account, cust=self.cust(account))

    def remit(self, minute, amount, account="A-1"):
        return env(self.sid, self.next(), "REMITTANCE_IN", minute, customer=self.cust(account), account_id=account,
                   amount=amount, source_country="AE")

    def bill(self, minute, amount, account="A-1"):
        return env(self.sid, self.next(), "BILL_PAY", minute, customer=self.cust(account), account_id=account,
                   amount=amount, biller_category="UTILITY")

    def verdict(self, minute, ref, value):
        return verdict(self.sid, self.next(), minute, ref, value)

    def rules_update(self, minute, rs):
        return env(self.sid, self.next(), "RULES_UPDATE", minute, rules=rs)

    async def probe(self, minute, *accounts):
        """1-taka remittance into each account: compares every balance with the model."""
        for a in accounts:
            await self.send(self.remit(minute, 1, a), f"probe {a}")

    def at(self, ev, ts_str):
        ev["ts"] = ev["received_at"] = ts_str
        return ev


ACC3 = [("A-1", "C-1", 100000), ("A-2", "C-2", 50000), ("A-3", "C-3", 20000)]


# ---------------------------------------------------------------- pipeline precedence

async def test_frozen_with_insufficient_funds_is_account_frozen(client):
    n = Night(client, "AUD-P1", rules=ruleset(("F", 10, DECL_FRZ_50K)))
    await n.open()
    r = await n.send(n.tx(1, 60000))
    assert r["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    await n.send(n.tx(2, 10 ** 9))                       # frozen AND insufficient -> ACCOUNT_FROZEN
    await n.send(n.tx(3, 5))
    await n.probe(4, "A-1", "A-2")


async def test_frozen_account_receives_salary_remittance_and_internal(client):
    n = Night(client, "AUD-P2", rules=ruleset(("F", 10, DECL_FRZ_50K)))
    await n.open()
    await n.send(n.tx(1, 55000))                          # freezes A-1
    await n.send(n.sal(2, 7000))
    await n.send(n.remit(3, 3000))
    await n.send(n.tx(4, 2000, account="A-2", payee="A-1", rail="INTERNAL"))   # approved -> credits frozen A-1
    await n.probe(5, "A-1", "A-2")
    await n.send(n.tx(6, 1, account="A-1"))               # still frozen


async def test_insufficient_funds_beats_matching_fraud_rule(client):
    n = Night(client, "AUD-P3", accounts=[("A-1", "C-1", 500), ("A-2", "C-2", 50000)],
              rules=ruleset(("F", 10, DECL_FRZ_50K), ("H", 20, HOLD_ALL)))
    await n.open()
    r = await n.send(n.tx(1, 60000))
    assert r["matched_rules"] == [] and r["actions"] == [] and not r.get("facts")
    await n.send(n.tx(2, 10))                             # not frozen: insufficient funds declines do not freeze


async def test_withdraw_exact_plus_minus_one(client):
    n = Night(client, "AUD-P4", accounts=[("A-1", "C-1", 1000), ("A-2", "C-2", 1000), ("A-3", "C-3", 1000)])
    await n.open()
    await n.send(n.tx(1, 1001, account="A-1"))            # 1 above -> INSUFFICIENT
    await n.send(n.tx(2, 1000, account="A-1"))            # exactly -> APPROVE, 0
    await n.send(n.tx(3, 999, account="A-2"))             # 1 below -> APPROVE, 1
    await n.send(n.tx(4, 1, account="A-1"))               # 0 left -> INSUFFICIENT
    await n.send(n.tx(5, 1, account="A-2"))               # exactly 1 -> APPROVE
    await n.probe(6, "A-1", "A-2", "A-3")


# ---------------------------------------------------------------- HOLD and verdicts

async def test_hold_reserves_counts_for_funds_and_credit_follows(client):
    n = Night(client, "AUD-H1", accounts=[("A-1", "C-1", 5000), ("A-2", "C-2", 1)],
              rules=ruleset(("H", 10, HOLD_GE_1000)))
    await n.open()
    await n.send(n.tx(1, 3000))                          # HOLD, avail 2000
    await n.send(n.tx(2, 2500))                          # INSUFFICIENT (reservation counts)
    await n.send(n.tx(3, 2000))                          # HOLD exactly, avail 0
    await n.send(n.sal(4, 600))                          # credit after holds
    await n.send(n.tx(5, 500))                           # under rule -> APPROVE, 100
    await n.probe(6, "A-1")


async def test_fraud_releases_once_legit_captures_once_repeats_and_conflicts(client):
    n = Night(client, "AUD-H2", rules=ruleset(("H", 10, HOLD_ALL)), capacity=10)
    await n.open()
    a = n.tx(1, 10000)
    await n.send(a)                                      # seq 2 HOLD 90000
    b = n.tx(2, 20000)
    await n.send(b)                                      # seq 3 HOLD 70000
    await n.send(n.verdict(3, a["seq"], "FRAUD"))        # release 80000
    await n.send(n.verdict(4, a["seq"], "FRAUD"))        # repeat: nothing
    await n.send(n.verdict(5, a["seq"], "LEGIT"))        # conflicting later: nothing
    await n.send(n.verdict(6, b["seq"], "LEGIT"))        # capture: no second debit
    await n.send(n.verdict(7, b["seq"], "LEGIT"))
    dup = await post(client, verdict("AUD-H2", n.seq, 7, b["seq"], "LEGIT"))    # duplicate delivery
    assert dup == (200, ACK)
    await n.send(n.verdict(8, b["seq"], "FRAUD"))        # conflicting after capture: nothing
    await n.probe(9, "A-1", "A-2")


async def test_verdicts_without_money_effect(client):
    n = Night(client, "AUD-H3", accounts=[("A-1", "C-1", 100000), ("A-2", "C-2", 100)],
              rules=ruleset(("H", 10, HOLD_GE_1000)))
    await n.open()
    ap = n.tx(1, 500)
    await n.send(ap)                                     # APPROVED
    dec = n.tx(2, 5000, account="A-2")
    await n.send(dec)                                    # DECLINED (insufficient)
    lg = env("AUD-H3", n.next(), "LOGIN", 3, customer=customer("C-1"), device_id="D", geo="Dhaka", success=True)
    await n.send(lg)                                     # non-money
    for ref in (ap["seq"], dec["seq"], lg["seq"], 1):
        await n.send(n.verdict(4, ref, "LEGIT"))
        await n.send(n.verdict(4, ref, "FRAUD"))         # no refund for the approved one
    v_self = n.next()
    await n.send(verdict("AUD-H3", v_self, 5, v_self, "FRAUD"))       # refers to itself
    fut = n.seq + 3
    await n.send(n.verdict(5, fut, "FRAUD"))             # future seq
    await n.send(n.tx(6, 100))                           # filler
    held = n.tx(7, 4000, payee="X-FUT")                  # == fut: held; earlier future verdict must not touch it
    assert held["seq"] == fut
    await n.send(held)
    await n.send(n.verdict(8, 999, "FRAUD"))             # never processed
    await n.probe(9, "A-1", "A-2")


async def test_held_card_cashout_billpay_resolved(client):
    n = Night(client, "AUD-H4", rules=ruleset(("H", 10, HOLD_ALL)), capacity=10)
    await n.open()
    c = card("AUD-H4", n.next(), 1, 3000)
    await n.send(c)
    m = cashout("AUD-H4", n.next(), 2, 4000)
    await n.send(m)
    b = n.bill(3, 5000)
    await n.send(b)
    await n.send(n.verdict(4, c["seq"], "FRAUD"))
    await n.send(n.verdict(5, m["seq"], "LEGIT"))
    await n.send(n.verdict(6, b["seq"], "FRAUD"))
    await n.send(n.verdict(7, b["seq"], "LEGIT"))
    await n.probe(8, "A-1")
    # FRAUD on non-TRANSFER does not mark anything; model asserts subsequent behaviour unchanged
    assert n.model.fraud == set()


async def test_skipped_seq_verdict_has_no_effect_and_marks_nothing(client):
    n = Night(client, "AUD-H5", rules=ruleset(("D", 5, DECL_FRAUD_PAYEE), ("H", 10, HOLD_GE_1000)), gap_ms=200)
    await n.open()
    lost = n.tx(1, 5000, payee="X-LOST")                 # seq 2: never delivered in time
    v = n.verdict(2, lost["seq"], "FRAUD")              # seq 3 waits, then gap gives up seq 2
    await n.send(v)
    st, body = await post(client, lost)
    assert st == 409 and body == {"error": "STALE_SEQ"}
    await n.send(n.tx(3, 500, payee="X-LOST", account="A-2"))   # payee must NOT be confirmed fraud
    await n.probe(4, "A-1", "A-2")


# ---------------------------------------------------------------- capacity

async def test_capacity_shared_across_customers_and_not_restored(client):
    n = Night(client, "AUD-C1", accounts=ACC3, rules=ruleset(("H", 10, HOLD_GE_1000)), capacity=2)
    await n.open()
    h1 = n.tx(1, 1000, account="A-1")
    await n.send(h1)                                     # HOLD
    await n.send(n.tx(2, 1000, account="A-2"))           # HOLD (capacity now used)
    await n.send(n.verdict(3, h1["seq"], "LEGIT"))       # resolving does not restore
    r = await n.send(n.tx(4, 2000, account="A-3"))
    assert r["decision"] == "APPROVE" and r["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"] and r["matched_rules"] == ["H"]
    await n.send(n.tx(5, 3000, account="A-1"))           # still exceeded; exceeded ones consumed nothing
    await n.send(n.tx(29.9, 1500, account="A-2"))        # 22:59:54 same hour
    await n.send(n.tx(30, 1500, account="A-2"))          # 23:00 -> new hour -> HOLD
    await n.probe(31, "A-1", "A-2", "A-3")


async def test_capacity_zero_never_holds(client):
    n = Night(client, "AUD-C2", rules=ruleset(("H", 10, HOLD_ALL)), capacity=0)
    await n.open()
    for i in range(3):
        r = await n.send(n.tx(1 + i, 100 + i))
        assert r["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    await n.probe(5, "A-1")


async def test_capacity_across_midnight(client):
    n = Night(client, "AUD-C3", accounts=ACC3, rules=ruleset(("H", 10, HOLD_ALL)), capacity=2)
    await n.open()
    for ts_str, acct in (("2026-12-10T23:59:58+06:00", "A-1"), ("2026-12-10T23:59:59+06:00", "A-2"),
                         ("2026-12-10T23:59:59+06:00", "A-3"), ("2026-12-11T00:00:00+06:00", "A-3"),
                         ("2026-12-11T00:00:01+06:00", "A-1"), ("2026-12-11T00:00:01+06:00", "A-2")):
        await n.send(n.at(n.tx(0, 1000, account=acct), ts_str), ts_str)
    await n.probe(0, "A-1", "A-2", "A-3")


async def test_default_hold_uses_capacity_d10(client):
    n = Night(client, "AUD-C4", rules=ruleset(("S", 10, STOP_APPROVE_SMALL), default=("HOLD", "NONE")), capacity=1)
    await n.open()
    await n.send(n.tx(1, 5))                             # stop rule APPROVE
    await n.send(n.tx(2, 500))                           # default HOLD
    r = await n.send(n.tx(3, 600))                       # default HOLD -> capacity exceeded
    assert r["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"] and r["matched_rules"] == []
    await n.probe(4, "A-1")


# ---------------------------------------------------------------- INTERNAL

async def test_internal_approved_conserves_money(client):
    n = Night(client, "AUD-I1")
    await n.open()
    await n.send(n.tx(1, 12345, payee="A-2", rail="INTERNAL"))
    await n.send(n.tx(2, 345, account="A-2", payee="A-1", rail="INTERNAL"))
    assert sum(n.model.bal.values()) == 150000
    await n.probe(3, "A-1", "A-2")


async def test_internal_held_legit_twice_credits_once_fraud_releases(client):
    n = Night(client, "AUD-I2", rules=ruleset(("H", 10, HOLD_GE_1000)), capacity=5)
    await n.open()
    h = n.tx(1, 4000, payee="A-2", rail="INTERNAL")
    await n.send(h)
    await n.probe(2, "A-2")                              # not credited yet
    await n.send(n.tx(3, 50, payee="X-1"))               # other traffic between
    await n.send(n.verdict(4, h["seq"], "LEGIT"))
    await n.send(n.tx(5, 60, account="A-2", payee="X-2"))
    await n.send(n.verdict(6, h["seq"], "LEGIT"))        # second LEGIT: no second credit
    await n.probe(7, "A-1", "A-2")
    f = n.tx(8, 5000, payee="A-2", rail="INTERNAL")
    await n.send(f)
    await n.send(n.verdict(9, f["seq"], "FRAUD"))        # sender gets it back, receiver nothing
    await n.send(n.verdict(10, f["seq"], "LEGIT"))
    await n.probe(11, "A-1", "A-2")


async def test_internal_frozen_receiver_and_frozen_sender(client):
    n = Night(client, "AUD-I3", rules=ruleset(("F", 10, DECL_FRZ_50K)))
    await n.open()
    await n.send(n.tx(1, 50000, account="A-2"))          # freezes A-2 (50000 >= 50000)
    await n.send(n.tx(2, 700, payee="A-2", rail="INTERNAL"))     # frozen receiver credited
    await n.send(n.tx(3, 100, account="A-2", payee="A-1", rail="INTERNAL"))   # frozen sender declined
    await n.probe(4, "A-1", "A-2")


async def test_internal_circular_burst_out_of_order(client):
    n = Night(client, "AUD-I4", accounts=[("A-1", "C-1", 100), ("A-2", "C-2", 0), ("A-3", "C-3", 0)])
    await n.open()
    evs = [n.tx(1, 100, account="A-1", payee="A-2", rail="INTERNAL"),
           n.tx(1, 100, account="A-2", payee="A-3", rail="INTERNAL"),
           n.tx(1, 100, account="A-3", payee="A-1", rail="INTERNAL"),
           n.tx(1, 100, account="A-1", payee="A-2", rail="INTERNAL")]
    order = [3, 1, 2, 0]
    results = await asyncio.gather(*(post(client, evs[i]) for i in order))
    got = {evs[i]["seq"]: r for i, r in zip(order, results)}
    for ev in evs:                                       # model in seq order
        st, body = got[ev["seq"]]
        assert st == 200
        check(body, n.model.apply(ev), f"circular seq {ev['seq']}")
    await n.probe(2, "A-1", "A-2", "A-3")


async def test_internal_capacity_exceeded_credits_receiver_now(client):
    n = Night(client, "AUD-I5", rules=ruleset(("H", 10, HOLD_ALL)), capacity=1)
    await n.open()
    await n.send(n.tx(1, 10, payee="X-1"))               # takes the only slot
    r = await n.send(n.tx(2, 900, payee="A-2", rail="INTERNAL"))
    assert r["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    await n.probe(3, "A-1", "A-2")


# ---------------------------------------------------------------- FREEZE

async def test_freeze_format_two_rules_one_action_others_unaffected(client):
    n = Night(client, "AUD-F1", accounts=ACC3,
              rules=ruleset(("F1", 10, DECL_FRZ_50K), ("F2", 20, DECL_FRZ_40K), ("H", 30, HOLD_GE_1000)))
    await n.open()
    r = await n.send(n.tx(1, 60000))
    assert r["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    await n.send(n.tx(2, 1000, account="A-2"))           # other account fine (HOLD)
    await n.send(n.tx(3, 5, account="A-3"))
    await n.send(n.tx(4, 5, account="A-1"))
    await n.probe(5, "A-1", "A-2", "A-3")


async def test_freeze_only_on_final_decline_with_freeze_rule(client):
    n = Night(client, "AUD-F2", accounts=ACC3, rules=ruleset(("HF", 10, HOLD_FRZ_FLAG), ("D", 20, DECL_70K)))
    await n.open()
    await n.send(n.tx(1, 35000))                         # HOLD with freeze flag -> no freeze
    await n.send(n.tx(2, 10, account="A-1"))             # not frozen
    await n.send(n.tx(3, 45000, account="A-2"))          # only HOLD rule
    r = await n.send(n.tx(4, 49000 - 45000 + 1, account="A-2"))   # small, not frozen
    assert r["decision"] != "DECLINE"
    n2 = Night(client, "AUD-F2b", accounts=[("A-1", "C-1", 200000)], rules=ruleset(("HF", 10, HOLD_FRZ_FLAG), ("D", 20, DECL_70K)))
    await n2.open()
    r = await n2.send(n2.tx(1, 80000))                   # DECLINE (no freeze flag) + HOLD-with-freeze matched -> no freeze
    assert r["decision"] == "DECLINE" and r["actions"] == []
    await n2.send(n2.tx(2, 100))


async def test_freeze_persists_rules_update_and_verdicts_duplicate_same(client):
    n = Night(client, "AUD-F3", rules=ruleset(("F", 10, DECL_FRZ_50K)))
    await n.open()
    fz = n.tx(1, 50000)
    first = await n.send(fz)
    st, again = await post(client, fz)                   # duplicate of freezing event
    assert st == 200 and again == first
    await n.send(n.rules_update(2, ruleset(("H", 10, HOLD_GE_1000), default=("APPROVE", "NONE"))))
    await n.send(n.verdict(3, fz["seq"], "LEGIT"))
    await n.send(n.tx(4, 10))                             # still frozen
    await n.send(n.tx(5, 2000, account="A-2"))           # other account: HOLD by new rules
    await n.probe(6, "A-1", "A-2")


# ---------------------------------------------------------------- confirmed fraud

async def test_fraud_verdict_marks_payee_for_any_decision(client):
    accts = [("A-1", "C-1", 100000), ("A-2", "C-2", 10), ("A-3", "C-3", 100000), ("A-4", "C-4", 100000)]
    n = Night(client, "AUD-CF1", accounts=accts,
              rules=ruleset(("D", 5, DECL_FRAUD_PAYEE), ("F", 10, DECL_FRZ_50K), ("H", 20, HOLD_GE_1000)))
    await n.open()
    ap = n.tx(1, 500, payee="X-AP")                      # approved
    ins = n.tx(2, 5000, account="A-2", payee="X-INS")    # insufficient funds
    await n.send(ap)
    await n.send(ins)
    await n.send(n.tx(3, 60000, account="A-3", payee="X-ZZ"))     # freezes A-3
    fr = n.tx(4, 10, account="A-3", payee="X-FRZ")       # ACCOUNT_FROZEN
    await n.send(fr)
    hd = n.tx(5, 2000, account="A-4", payee="X-HELD")    # held
    await n.send(hd)
    for i, ev in enumerate((ap, ins, fr, hd)):
        await n.send(n.verdict(6 + i, ev["seq"], "FRAUD"))
    for i, p in enumerate(("X-AP", "X-INS", "X-FRZ", "X-HELD")):   # other customers now hit the rule
        r = await n.send(n.tx(10 + i, 100, account="A-1" if i % 2 else "A-4", payee=p))
        assert r["decision"] == "DECLINE" and r["matched_rules"] == ["D"]
    await n.probe(20, "A-1", "A-2", "A-3", "A-4")


async def test_confirmed_fraud_survives_rules_update_no_session_leak(client):
    rs = ruleset(("D", 5, DECL_FRAUD_PAYEE))
    n = Night(client, "AUD-CF2", rules=rs)
    other = Night(client, "AUD-CF2-OTHER", rules=rs)
    await n.open()
    await other.open()
    t = n.tx(1, 300, payee="X-MULE")
    await n.send(t)
    await n.send(n.verdict(2, t["seq"], "FRAUD"))
    await n.send(n.rules_update(3, ruleset(("D2", 1, DECL_FRAUD_PAYEE), ("H", 9, HOLD_GE_1000))))
    r = await n.send(n.tx(4, 100, account="A-2", payee="X-MULE"))
    assert r["decision"] == "DECLINE" and r["facts"].get("counterparty.confirmed_fraud") is True
    r2 = await other.send(other.tx(4, 100, account="A-2", payee="X-MULE"))
    assert r2["decision"] == "APPROVE" and r2["facts"].get("counterparty.confirmed_fraud") is False


# ---------------------------------------------------------------- combined scenarios

async def test_scenario_C_capacity_multi_customer_then_midnight(client):
    n = Night(client, "AUD-SC", accounts=ACC3, rules=ruleset(("H", 10, HOLD_GE_1000)), capacity=2)
    await n.open()
    T = lambda hh, mm, ss=0, d=10: f"2026-12-{d:02d}T{hh:02d}:{mm:02d}:{ss:02d}+06:00"  # noqa: E731
    h1 = n.at(n.tx(0, 1000, account="A-1"), T(23, 10))
    await n.send(h1)
    await n.send(n.at(n.tx(0, 1000, account="A-2"), T(23, 20)))
    await n.send(n.at(n.verdict(0, h1["seq"], "FRAUD"), T(23, 25)))
    r = await n.send(n.at(n.tx(0, 1000, account="A-3"), T(23, 40)))
    assert r["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    r = await n.send(n.at(n.tx(0, 1000, account="A-3"), T(0, 0, 0, 11)))
    assert r["decision"] == "HOLD"
    await n.probe(0, "A-1", "A-2", "A-3")


async def test_scenario_E_fraud_on_approved_then_rules_update_then_other_customer(client):
    n = Night(client, "AUD-SE", accounts=ACC3, rules=ruleset(("H", 10, HOLD_GE_1000)))
    await n.open()
    t = n.tx(1, 200, payee="X-E")
    await n.send(t)
    await n.send(n.verdict(2, t["seq"], "FRAUD"))        # approved: no refund
    await n.send(n.rules_update(3, ruleset(("D", 10, DECL_FRAUD_PAYEE))))
    await n.send(n.tx(4, 300, account="A-3", payee="X-E"))
    await n.send(n.tx(5, 300, account="A-2", payee="X-OK"))
    await n.probe(6, "A-1", "A-2", "A-3")


async def test_scenario_F_freeze_then_credits_then_outgoing(client):
    n = Night(client, "AUD-SF", rules=ruleset(("F", 10, DECL_FRZ_50K)))
    await n.open()
    await n.send(n.tx(1, 99999))
    await n.send(n.sal(2, 1000))
    await n.send(n.remit(3, 2000))
    await n.send(n.tx(4, 1))
    await n.send(cashout("AUD-SF", n.next(), 5, 1))
    await n.send(card("AUD-SF", n.next(), 6, 1))
    await n.send(n.bill(7, 1))
    await n.probe(8, "A-1", "A-2")


async def test_scenario_R_out_of_order_dups_update_funds_capacity_verdicts(client):
    n = Night(client, "AUD-SR", accounts=[("A-1", "C-1", 5000), ("A-2", "C-2", 3000), ("A-3", "C-3", 100000)],
              rules=ruleset(("H", 10, HOLD_GE_1000)), capacity=2)
    await n.open()
    sid = n.sid
    evs = [
        n.tx(1, 2000, account="A-1", payee="X-R1"),                          # 2 HOLD
        n.tx(2, 1500, account="A-2", payee="X-R2"),                          # 3 HOLD (cap used)
        n.tx(3, 1200, account="A-3", payee="X-R3"),                          # 4 exceeded -> APPROVE
        n.tx(4, 4000, account="A-1", payee="X-R4"),                          # 5 insufficient (3000 avail)
        verdict(sid, n.next(), 5, 2, "FRAUD"),                               # 6 release 2000 + mark X-R1
        n.rules_update(6, ruleset(("D", 5, DECL_FRAUD_PAYEE), ("F", 7, DECL_FRZ_50K), ("H", 10, HOLD_GE_1000))),
        n.tx(7, 100, account="A-3", payee="X-R1"),                           # 8 DECLINE confirmed fraud
        verdict(sid, n.next(), 8, 3, "LEGIT"),                               # 9 capture
        n.tx(9, 60000, account="A-3", payee="X-R9"),                         # 10 freeze A-3
        n.sal(10, 500, account="A-3"),                                       # 11 credit frozen
        n.tx(11, 1000, account="A-1", payee="X-R5"),                         # 12 exceeded (same hour)
        verdict(sid, n.next(), 12, 4, "FRAUD"),                              # 13 approved one: no refund, marks X-R3
        n.tx(13, 50, account="A-2", payee="X-R3"),                           # 14 DECLINE
    ]
    order = list(range(len(evs)))[::-1]
    order = order[:3] + [0] + order[3:-1]                                    # reversed burst, seq2 not last
    sends = [evs[i] for i in order] + [evs[4], evs[0], evs[9]]               # plus duplicates
    results = await asyncio.gather(*(post(client, e) for e in sends))
    by_seq: dict[int, list] = {}
    for e, r in zip(sends, results):
        by_seq.setdefault(e["seq"], []).append(r)
    for ev in evs:
        exp = n.model.apply(ev)
        for st, body in by_seq[ev["seq"]]:
            assert st == 200, (ev["seq"], st, body)
            if ev["type"] in MONEY_OUT or ev["type"] in MONEY_IN:
                check(body, exp, f"R seq {ev['seq']}")
            else:
                assert body == ACK
    await n.probe(14, "A-1", "A-2", "A-3")


# ---------------------------------------------------------------- extra edges

async def test_default_decline_never_freezes_and_stop_blocks_freeze_rule(client):
    n = Night(client, "AUD-X1", accounts=[("A-1", "C-1", 200000), ("A-2", "C-2", 200000)],
              rules=ruleset(("S", 5, DECL_70K_STOP), ("F", 10, DECL_FRZ_50K)))
    await n.open()
    r = await n.send(n.tx(1, 80000))                     # stop rule DECLINE (no freeze); freeze rule not evaluated
    assert r["decision"] == "DECLINE" and r["actions"] == [] and r["matched_rules"] == ["S"]
    await n.send(n.tx(2, 10))                            # not frozen
    await n.send(n.rules_update(3, ruleset(default=("DECLINE", "NONE"))))
    r = await n.send(n.tx(4, 10, account="A-2"))         # default DECLINE: no matched rule, no freeze
    assert r["decision"] == "DECLINE" and r["actions"] == []
    await n.probe(5, "A-1", "A-2")


async def test_big_integer_balances_exact(client):
    big = 10 ** 20 + 7
    n = Night(client, "AUD-X2", accounts=[("A-1", "C-1", big), ("A-2", "C-2", 2 ** 63)],
              rules=ruleset(("H", 10, HOLD_GE_1000)))
    await n.open()
    h = n.tx(1, 10 ** 19 + 3, payee="A-2", rail="INTERNAL")
    await n.send(h)
    await n.send(n.verdict(2, h["seq"], "LEGIT"))
    await n.probe(3, "A-1", "A-2")


async def test_capacity_bucket_follows_ts_not_seq_order(client):
    n = Night(client, "AUD-X3", accounts=ACC3, rules=ruleset(("H", 10, HOLD_ALL)), capacity=1)
    await n.open()
    await n.send(n.at(n.tx(0, 100, account="A-1"), "2026-12-10T23:05:00+06:00"))   # 23h slot
    await n.send(n.at(n.tx(0, 100, account="A-2"), "2026-12-10T22:55:00+06:00"))   # earlier ts, 22h slot: HOLD
    await n.send(n.at(n.tx(0, 100, account="A-3"), "2026-12-10T23:59:59+06:00"))   # 23h full
    await n.send(n.at(n.tx(0, 100, account="A-3"), "2026-12-10T22:00:00+06:00"))   # 22h full
    await n.probe(0, "A-1", "A-2", "A-3")


async def test_fault_injected_error_after_hold_reserve_keeps_ledger_consistent(client, monkeypatch):
    """D17 robustness: an exception after step 7 must not leave a reservation behind an APPROVE answer."""
    import app.pipeline as pl
    n = Night(client, "AUD-X4", rules=ruleset(("H", 10, HOLD_ALL)))
    await n.open()
    real = pl.explain
    calls = {"n": 0}

    def boom(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("injected")
        return real(*a, **k)

    monkeypatch.setattr(pl, "explain", boom)
    t = n.tx(1, 1000)
    st, body = await post(client, t)
    assert st == 200
    # Self-consistency: if we answered APPROVE, the 1000 must be a final debit and a FRAUD verdict must not refund;
    # if the hold stands, the stored decision must be HOLD so a FRAUD verdict releases it.
    await post(client, verdict(n.sid, n.next(), 2, t["seq"], "FRAUD"))
    st, p = await post(client, n.remit(3, 1))
    if body["decision"] == "APPROVE":
        assert body["balance_after"] == 99000 and p["balance_after"] == 99001, (body, p)
    elif body["decision"] == "DECLINE":           # LED-01 fix: error before any money moved -> DECLINE, no effect
        assert body["balance_after"] == 100000 and p["balance_after"] == 100001, (body, p)
    else:
        assert body["decision"] == "HOLD" and p["balance_after"] == 100001, (body, p)


async def test_fault_injected_error_before_apply_answer_matches_ledger(client, monkeypatch):
    """D17: an error before step 7 answers APPROVE but leaves the ledger untouched -> stored APPROVE without debit."""
    import app.pipeline as pl
    n = Night(client, "AUD-X5", rules=ruleset(("H", 10, HOLD_GE_1000)))
    await n.open()

    def boom(*a, **k):
        raise RuntimeError("injected")

    monkeypatch.setattr(pl, "evaluate", boom)
    st, body = await post(client, n.tx(1, 500))
    assert st == 200
    if body["decision"] == "APPROVE":
        assert body["balance_after"] == 99500, f"APPROVE answered but nothing debited: {body}"


async def test_account_balance_fact_is_available_before_event(client, compiler):
    text = "AUD: hold when balance under 50000"
    compiler.register(text, compiled(LEAF("account.balance", "lt", 50000), "HOLD", "ACCOUNT_TAKEOVER"))
    RULES[text] = (compiled(LEAF("account.balance", "lt", 50000), "HOLD", "ACCOUNT_TAKEOVER"),
                   lambda e, m: m.bal[e["account_id"]] < 50000)
    n = Night(client, "AUD-X6", rules=ruleset(("B", 10, text), ("H", 20, HOLD_GE_1000)), capacity=10)
    await n.open()
    for i, amt in enumerate((30000, 25000, 500, 400)):
        before = n.model.bal["A-1"]
        ev = n.tx(1 + i, amt)
        r = await n.send(ev)
        assert r["facts"].get("account.balance") == before, (before, r)
    await n.probe(9, "A-1")


async def test_duplicate_of_hold_after_verdict_returns_original_response(client):
    n = Night(client, "AUD-X7", rules=ruleset(("H", 10, HOLD_ALL)))
    await n.open()
    h = n.tx(1, 4000)
    first = await n.send(h)
    await n.send(n.verdict(2, h["seq"], "FRAUD"))
    st, again = await post(client, h)
    assert st == 200 and again == first                  # same stored response, no new reservation
    await n.probe(3, "A-1")


async def test_fraud_on_internal_marks_internal_account_payee(client):
    n = Night(client, "AUD-X8", accounts=ACC3, rules=ruleset(("D", 5, DECL_FRAUD_PAYEE)))
    await n.open()
    t = n.tx(1, 100, payee="A-2", rail="INTERNAL")
    await n.send(t)
    await n.send(n.verdict(2, t["seq"], "FRAUD"))        # approved INTERNAL: receiver keeps the money
    r = await n.send(n.tx(3, 100, account="A-3", payee="A-2", rail="INTERNAL"))
    assert r["decision"] == "DECLINE" and r["facts"].get("counterparty.confirmed_fraud") is True
    await n.probe(4, "A-1", "A-2", "A-3")


async def test_hold_with_freeze_flag_capacity_exceeded_no_freeze(client):
    n = Night(client, "AUD-X9", rules=ruleset(("HF", 10, HOLD_FRZ_FLAG)), capacity=1)
    await n.open()
    await n.send(n.tx(1, 30000))                          # HOLD
    r = await n.send(n.tx(2, 30000))                      # exceeded -> APPROVE, no freeze
    assert r["actions"] == [] and r["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    await n.send(n.tx(3, 5))
    await n.probe(4, "A-1")


async def test_rejected_400_changes_nothing_then_valid_same_seq(client):
    n = Night(client, "AUD-X10", rules=ruleset(("H", 10, HOLD_ALL)), capacity=1)
    await n.open()
    seq = n.seq + 1
    bad = transfer(n.sid, seq, 1, 5000, payee="A-404", rail="INTERNAL")
    st, body = await post(client, bad)
    assert st == 400 and body.get("error") == "UNKNOWN_ACCOUNT"
    await n.send(n.tx(1, 700))                            # same seq, valid: must still get the capacity slot (HOLD)
    await n.probe(2, "A-1", "A-2")
