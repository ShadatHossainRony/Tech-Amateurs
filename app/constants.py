"""Constants from the spec (PS §7–§8): event types, enums, decisions."""

from __future__ import annotations

EVENT_TYPES = frozenset({
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE", "LOGIN",
    "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE", "SALARY_CREDIT",
    "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER",
})
MONEY_IN = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY = MONEY_IN | MONEY_OUT

RAILS = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
SEGMENTS = frozenset({"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"})
AGE_BANDS = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})
ENTRY_MODES = frozenset({"ONLINE", "POS"})
VERDICTS = frozenset({"FRAUD", "LEGIT"})

# Most severe decision wins when several rules match (design decision D2).
SEVERITY = {"APPROVE": 1, "HOLD": 2, "DECLINE": 3}


def ack_body() -> dict:
    """The exact response for every non-money event (PS §8.2)."""
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
