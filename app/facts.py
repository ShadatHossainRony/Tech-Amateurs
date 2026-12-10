"""Fact resolution: event fields, built-in facts and features (RL §1.5, §2; SPEC §8)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from app.features import FEATURES, compute_feature, get_path
from app.rules.engine import MISSING
from app.timeutil import dhaka_date, dhaka_hour, parse_date

EVENT_FIELDS = (
    "event.type", "event.amount", "event.account_id",
    "event.customer.id", "event.customer.segment", "event.customer.age_band",
    "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo",
    "event.geo", "event.device_id", "event.rail", "event.memo",
    "event.counterparty.account_id", "event.counterparty.bank", "event.counterparty.name",
    "event.counterparty.first_seen",
    "event.agent_id", "event.card_id",
    "event.merchant.id", "event.merchant.category", "event.merchant.country",
    "event.entry_mode", "event.biller_category", "event.source", "event.source_country",
    "event.success", "event.old_device_id", "event.new_device_id", "event.method",
    "event.beneficiary.account_id", "event.beneficiary.bank", "event.beneficiary.name",
    "event.ref_seq", "event.verdict",
)
_EVENT_FIELD_SET = frozenset(EVENT_FIELDS)


@dataclass
class FactContext:
    history: Sequence[dict]
    balance_before: int
    confirmed_fraud: set[str]


def _is_transfer(ev: dict) -> bool:
    return ev.get("type") == "TRANSFER"


def _geo_is_home(ev: dict, ctx: FactContext) -> Any:
    geo, home = get_path(ev, "geo"), get_path(ev, "customer.home_geo")
    if geo is MISSING or home is MISSING:
        return MISSING
    return geo == home


def _pct(ev: dict, ctx: FactContext) -> Any:
    amount, avg = get_path(ev, "amount"), get_path(ev, "customer.avg_monthly_out")
    if amount is MISSING or avg is MISSING:
        return MISSING
    return (amount * 100) // max(1, avg)


def _is_new(ev: dict, ctx: FactContext) -> Any:
    if not _is_transfer(ev):
        return MISSING
    return get_path(ev, "counterparty.first_seen") is MISSING


def _first_seen_days(ev: dict, ctx: FactContext) -> Any:
    if not _is_transfer(ev):
        return MISSING
    first = parse_date(get_path(ev, "counterparty.first_seen"))
    if first is None:
        return MISSING
    return (dhaka_date(ev["_t"]) - first).days


def _confirmed_fraud(ev: dict, ctx: FactContext) -> Any:
    if not _is_transfer(ev):
        return MISSING
    return get_path(ev, "counterparty.account_id") in ctx.confirmed_fraud


def _mins_since_beneficiary_add(ev: dict, ctx: FactContext) -> Any:
    if not _is_transfer(ev):
        return MISSING
    payee, customer = get_path(ev, "counterparty.account_id"), get_path(ev, "customer.id")
    if payee is MISSING or customer is MISSING:
        return MISSING
    for h in reversed(ctx.history):
        if h.get("type") == "BENEFICIARY_ADD" and get_path(h, "customer.id") == customer \
                and get_path(h, "beneficiary.account_id") == payee:
            return (ev["_t"] - h["_t"]) // 60
    return MISSING


BUILTINS: dict[str, Callable[[dict, FactContext], Any]] = {
    "account.balance": lambda ev, ctx: ctx.balance_before,
    "txn.hour": lambda ev, ctx: dhaka_hour(ev["_t"]),
    "txn.geo_is_home": _geo_is_home,
    "txn.amount_pct_of_monthly_avg": _pct,
    "counterparty.is_new": _is_new,
    "counterparty.first_seen_days": _first_seen_days,
    "counterparty.confirmed_fraud": _confirmed_fraud,
    "counterparty.mins_since_beneficiary_add": _mins_since_beneficiary_add,
}

KNOWN_KEYWORDS = _EVENT_FIELD_SET | frozenset(BUILTINS) | frozenset(FEATURES)


def resolve(name: str, ev: dict, ctx: FactContext) -> Any:
    """Value of a keyword for the current money-out event; MISSING if absent or undefined."""
    if name in FEATURES:
        return compute_feature(name, ev, ctx.history)
    if name in BUILTINS:
        return BUILTINS[name](ev, ctx)
    if name in _EVENT_FIELD_SET:
        return get_path(ev, name[len("event."):])
    return MISSING                       # not in the keyword table (incl. "UNDEFINED:...")


def is_reported(name: str) -> bool:
    """Facts echoed in responses: known built-ins and features, never event.* (PS §8.2)."""
    return name in KNOWN_KEYWORDS and not name.startswith("event.")
