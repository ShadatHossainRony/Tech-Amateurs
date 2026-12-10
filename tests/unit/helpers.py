"""Event builders for tests. Times are minutes after 22:30 Dhaka on 10 Dec 2026."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.timeutil import DHAKA, parse_ts

BASE = datetime(2026, 12, 10, 22, 30, tzinfo=DHAKA)


def ts(minute: float) -> str:
    return (BASE + timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%S+06:00")


def customer(cid: str = "C-1", home: str = "Rajshahi", avg: int = 30000, segment: str = "SALARIED") -> dict:
    return {"id": cid, "segment": segment, "age_band": "26-35", "account_age_days": 1000,
            "last_active_days": 1, "avg_monthly_out": avg, "home_geo": home}


def ruleset(*rules: tuple[str, int, str], default: tuple[str, str] = ("APPROVE", "NONE"), enabled: bool = True) -> dict:
    """rules: (id, priority, text)."""
    return {"version": "T", "default": {"decision": default[0], "reason": default[1]},
            "rules": [{"id": i, "priority": p, "enabled": enabled, "text": t} for i, p, t in rules]}


def env(sid: str, seq: int, typ: str, minute: float, **fields: Any) -> dict:
    ev = {"session_id": sid, "seq": seq, "type": typ, "ts": ts(minute), "received_at": ts(minute)}
    ev.update(fields)
    return ev


def start(sid: str, accounts: list[tuple[str, str, int]] | None = None, rules: dict | None = None,
          capacity: int = 5, gap_ms: int = 1500) -> dict:
    accounts = accounts or [("A-1", "C-1", 100000), ("A-2", "C-2", 50000)]
    return env(sid, 1, "SESSION_START", 0, config={
        "night_start": ts(0), "night_end": ts(330), "hold_capacity_per_hour": capacity, "gap_timeout_ms": gap_ms,
        "accounts": [{"account_id": a, "customer_id": c, "balance": b} for a, c, b in accounts],
        "rules": rules or ruleset(),
    })


def transfer(sid: str, seq: int, minute: float, amount: int, payee: str = "X-9", first_seen: str | None = None,
             rail: str = "NPSB", account: str = "A-1", cust: dict | None = None, device: str = "D-1",
             geo: str = "Dhaka", memo: Any = "__absent__") -> dict:
    ev = env(sid, seq, "TRANSFER", minute, customer=cust or customer(), account_id=account, amount=amount,
             rail=rail, device_id=device, geo=geo,
             counterparty={"account_id": payee, "bank": "Bank", "name": "Payee", "first_seen": first_seen})
    if memo != "__absent__":
        ev["memo"] = memo
    return ev


def login(sid: str, seq: int, minute: float, success: bool = False, device: str = "D-1", cust: dict | None = None) -> dict:
    return env(sid, seq, "LOGIN", minute, customer=cust or customer(), device_id=device, geo="Dhaka", success=success)


def sim_swap(sid: str, seq: int, minute: float, cust: dict | None = None) -> dict:
    return env(sid, seq, "SIM_SWAP", minute, customer=cust or customer())


def salary(sid: str, seq: int, minute: float, amount: int, account: str = "A-1", cust: dict | None = None) -> dict:
    return env(sid, seq, "SALARY_CREDIT", minute, customer=cust or customer(), account_id=account, amount=amount,
               source="Employer")


def cashout(sid: str, seq: int, minute: float, amount: int, agent: str = "AG-1", account: str = "A-1") -> dict:
    return env(sid, seq, "MFS_CASHOUT", minute, customer=customer(), account_id=account, amount=amount,
               agent_id=agent, geo="Dhaka")


def card(sid: str, seq: int, minute: float, amount: int, card_id: str = "K-1", account: str = "A-1") -> dict:
    return env(sid, seq, "CARD_TXN", minute, customer=customer(), account_id=account, amount=amount, card_id=card_id,
               merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="ONLINE")


def verdict(sid: str, seq: int, minute: float, ref: int, value: str) -> dict:
    return env(sid, seq, "ANALYST_VERDICT", minute, ref_seq=ref, verdict=value)


def beneficiary_add(sid: str, seq: int, minute: float, payee: str, cust: dict | None = None) -> dict:
    return env(sid, seq, "BENEFICIARY_ADD", minute, customer=cust or customer(),
               beneficiary={"account_id": payee, "bank": "Bank", "name": "Payee"})


def hist(*events: dict) -> list[dict]:
    """Events with the internal epoch time the pipeline adds."""
    for e in events:
        e["_t"] = parse_ts(e["ts"])
    return list(events)


async def post(client, ev: dict) -> tuple[int, dict]:
    resp = await client.post("/decide", json=ev)
    return resp.status_code, resp.json()


# Compiled rules used by the ledger tests (registered with the stand-in compiler).
LEAF = lambda fact, op, value: {"fact": fact, "op": op, "value": value}  # noqa: E731


def compiled(when: dict, decision: str, reason: str = "NONE", freeze: bool = False, stop: bool = False) -> dict:
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}
