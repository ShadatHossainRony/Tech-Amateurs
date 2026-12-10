"""Human-readable explanation for money events (PS §8.2; not scored, but required)."""

from __future__ import annotations

import json
from typing import Any


def _fmt(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value


def _facts(facts: dict[str, Any]) -> str:
    if not facts:
        return ""
    return "; facts: " + ", ".join(f"{k}={_fmt(v)}" for k, v in facts.items()) + "."


def explain(decision: str, reasons: list[str], matched: list[str], facts: dict[str, Any],
            account_id: str, note: str | None = None) -> str:
    codes = ", ".join(reasons)
    if note == "money_in":
        return f"APPROVE: money credited to {account_id} (NONE)."
    if note == "frozen":
        return f"DECLINE: account {account_id} is frozen (ACCOUNT_FROZEN)."
    if note == "funds":
        return f"DECLINE: available balance of {account_id} is lower than the amount (INSUFFICIENT_FUNDS)."
    if note == "capacity":
        return (f"APPROVE: rules said HOLD by {', '.join(matched)} but this hour's analyst capacity is "
                f"used up (HOLD_CAPACITY_EXCEEDED){_facts(facts) or '.'}")
    if matched:
        text = f"{decision} by {', '.join(matched)} ({codes})"
    else:
        text = f"{decision} by default, no rule matched ({codes})"
    if note == "freeze":
        text += f"; account {account_id} frozen"
    return text + (_facts(facts) or ".")
