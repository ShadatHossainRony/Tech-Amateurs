"""The 49 features of the keyword table (RL §1.6, §2; SPEC §8.3), as declarative specs.

History = every valid, non-duplicate event already processed in this night, in seq order
(declined and non-money events included). The current event is NOT in it; the "+cur" features
add it explicitly.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from app.rules.engine import MISSING, json_type

OUT4 = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


def get_path(obj: Any, path: str) -> Any:
    """Dotted path into an event; absent or null -> MISSING. Arrays are not addressable."""
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return MISSING if cur is None else cur


def _same(a: Any, b: Any) -> bool:
    """Equality where values of different JSON types differ ("5" != 5, True != 1)."""
    return json_type(a) == json_type(b) and a == b


def _amount(e: dict) -> int | None:
    a = e.get("amount")
    return a if isinstance(a, int) and not isinstance(a, bool) else None


def _failed(e: dict) -> bool:
    return e.get("success") is False


def _succeeded(e: dict) -> bool:
    return e.get("success") is True


@dataclass(frozen=True)
class FeatureSpec:
    types: frozenset[str]
    key: str
    agg: str                                   # count | distinct | sum | max | latest | mins_since
    field: str | None = None
    window: int | None = None                  # minutes; None = whole history
    include_current: bool = False
    filter: Callable[[dict], bool] | None = None
    empty: Any = 0                             # value when nothing counts


def _f(types, key, agg, field=None, window=None, cur=False, flt=None, empty=0) -> FeatureSpec:
    return FeatureSpec(frozenset(types), key, agg, field, window, cur, flt, empty)


FEATURES: dict[str, FeatureSpec] = {
    "f.agents_90m": _f({"MFS_CASHOUT"}, "account_id", "distinct", "agent_id", 90, cur=True),
    "f.bills_20m": _f({"BILL_PAY"}, "account_id", "count", window=20),
    "f.card_30m": _f({"CARD_TXN"}, "card_id", "count", window=30),
    "f.card_cnt_5m": _f({"CARD_TXN"}, "card_id", "count", window=5),
    "f.card_count_10m": _f({"CARD_TXN"}, "card_id", "count", window=10),
    "f.card_max_120m": _f({"CARD_TXN"}, "card_id", "max", "amount", 120, cur=True, empty=MISSING),
    "f.card_max_30m": _f({"CARD_TXN"}, "card_id", "max", "amount", 30, empty=MISSING),
    "f.card_txn_15m": _f({"CARD_TXN"}, "card_id", "count", window=15),
    "f.cash_count_60m": _f({"MFS_CASHOUT"}, "customer.id", "count", window=60),
    "f.cash_max_45m": _f({"MFS_CASHOUT"}, "account_id", "max", "amount", 45, empty=MISSING),
    "f.cashouts_10m": _f({"MFS_CASHOUT"}, "account_id", "count", window=10),
    "f.cp_senders_30m": _f({"TRANSFER"}, "counterparty.account_id", "distinct", "account_id", 30, cur=True),
    "f.cust_amt_60m": _f({"TRANSFER", "LOGIN"}, "customer.id", "sum", "amount", 60),
    "f.dev_big_60m": _f({"TRANSFER", "MFS_CASHOUT"}, "device_id", "count", window=60,
                        flt=lambda e: (_amount(e) or 0) >= 10000),
    "f.dev_fail_30m": _f({"LOGIN"}, "device_id", "count", window=30, flt=_failed),
    "f.dev_people_60m": _f({"LOGIN", "TRANSFER"}, "device_id", "distinct", "customer.id", 60),
    "f.devices_60m": _f({"LOGIN"}, "customer.id", "distinct", "device_id", 60),
    "f.failed_25m": _f({"LOGIN"}, "customer.id", "count", window=25, flt=_failed),
    **{f"f.failed_logins_{n}m": _f({"LOGIN"}, "customer.id", "count", window=n, flt=_failed)
       for n in (20, 30, 45, 60)},
    "f.last_memo": _f({"TRANSFER"}, "account_id", "latest", "memo", empty=MISSING),
    "f.last_out_memo": _f({"TRANSFER", "MFS_CASHOUT"}, "account_id", "latest", "memo", empty=MISSING),
    "f.last_reset_method": _f({"PASSWORD_RESET"}, "customer.id", "latest", "method", empty=MISSING),
    "f.mins_since_device_change": _f({"DEVICE_CHANGE"}, "customer.id", "mins_since", empty=MISSING),
    "f.mins_since_fail": _f({"LOGIN"}, "customer.id", "mins_since", flt=_failed, empty=MISSING),
    "f.mins_since_login": _f({"LOGIN"}, "customer.id", "mins_since", flt=_succeeded, empty=MISSING),
    "f.mins_since_out": _f(OUT4, "account_id", "mins_since", empty=MISSING),
    "f.mins_since_reset": _f({"PASSWORD_RESET"}, "customer.id", "mins_since", empty=MISSING),
    "f.mins_since_sim_swap": _f({"SIM_SWAP"}, "customer.id", "mins_since", empty=MISSING),
    "f.new_device": _f({"DEVICE_CHANGE"}, "customer.id", "latest", "new_device_id", empty=MISSING),
    "f.out_cnt_60m": _f(OUT4, "account_id", "count", window=60),
    **{f"f.out_count_{n}m": _f(OUT4, "account_id", "count", window=n) for n in (10, 15, 20, 25, 30)},
    "f.out_new_sum_90m": _f({"TRANSFER"}, "account_id", "sum", "amount", 90,
                            flt=lambda e: get_path(e, "counterparty.first_seen") is MISSING),
    "f.out_sum_30m_inc": _f(OUT4, "account_id", "sum", "amount", 30, cur=True),
    **{f"f.out_sum_{n}m": _f(OUT4, "account_id", "sum", "amount", n) for n in (15, 30, 60, 90)},
    "f.payers_60m": _f({"TRANSFER"}, "counterparty.account_id", "distinct", "account_id", 60),
    "f.senders_15m": _f({"TRANSFER"}, "counterparty.account_id", "distinct", "account_id", 15, cur=True),
    "f.senders_to_cp_60m": _f({"TRANSFER"}, "counterparty.account_id", "distinct", "account_id", 60, cur=True),
    "f.small_card_10m": _f({"CARD_TXN"}, "card_id", "count", window=10,
                           flt=lambda e: _amount(e) is not None and _amount(e) <= 100),
    "f.tr_max_60m": _f({"TRANSFER"}, "account_id", "max", "amount", 60, empty=MISSING),
}


def compute_feature(name: str, ev: dict, history: Sequence[dict]) -> Any:
    spec = FEATURES.get(name)
    if spec is None:
        return MISSING
    key = get_path(ev, spec.key)
    if key is MISSING:
        return MISSING                    # the current event has no value at the feature's key
    t = ev["_t"]
    lo = t - spec.window * 60 if spec.window is not None else None

    picked: list[dict] = []
    for h in history:
        if h.get("type") not in spec.types:
            continue
        hk = get_path(h, spec.key)
        if hk is MISSING or not _same(hk, key):
            continue
        if spec.filter is not None and not spec.filter(h):
            continue
        if lo is not None and not (lo <= h["_t"] <= t):
            continue
        picked.append(h)
    if spec.include_current and ev.get("type") in spec.types and (spec.filter is None or spec.filter(ev)):
        picked.append(ev)

    if spec.agg == "count":
        return len(picked)
    if spec.agg == "distinct":
        values = {(json_type(v), v) for v in (get_path(e, spec.field) for e in picked) if v is not MISSING}
        return len(values)
    if spec.agg == "sum":
        return sum(a for a in (_amount(e) for e in picked) if a is not None)
    if spec.agg == "max":
        amounts = [a for a in (_amount(e) for e in picked) if a is not None]
        return max(amounts) if amounts else spec.empty
    if not picked:
        return spec.empty
    latest = picked[-1]
    if spec.agg == "latest":
        return get_path(latest, spec.field)
    if spec.agg == "mins_since":
        return (t - latest["_t"]) // 60
    return MISSING
