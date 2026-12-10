"""Condition and ruleset evaluation (RL §1.2–1.4; design decision D2, D3).

Compiled rules come from the rule compiler as plain dicts:
    {"id", "priority", "when": condition, "then": {"decision", "reason", "freeze"}, "stop"}
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from app.constants import SEVERITY


class _Missing:
    __slots__ = ()

    def __repr__(self) -> str:
        return "MISSING"


MISSING: Any = _Missing()


def json_type(v: Any) -> str:
    """JSON type name. Booleans are not numbers (RL §1.4)."""
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, list):
        return "array"
    if isinstance(v, dict):
        return "object"
    return "unknown"


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _same(a: Any, b: Any) -> bool:
    ta = json_type(a)
    return ta == json_type(b) and ta in ("string", "number", "boolean") and a == b


def _fold(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(fact: Any, op: str, value: Any) -> bool:
    if op == "is_missing":
        return fact is MISSING or fact is None
    if fact is MISSING or fact is None:
        return False                      # includes neq / not_in (RL §1.4)
    if op == "eq":
        return _same(fact, value)
    if op == "neq":
        t = json_type(fact)
        return t == json_type(value) and t in ("string", "number", "boolean") and fact != value
    if op in ("gt", "gte", "lt", "lte"):
        if not (_is_num(fact) and _is_num(value)):
            return False
        if op == "gt":
            return fact > value
        if op == "gte":
            return fact >= value
        if op == "lt":
            return fact < value
        return fact <= value
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        found = any(_same(fact, e) for e in value)
        return found if op == "in" else not found
    if op == "contains_any":
        if not isinstance(fact, str) or not isinstance(value, list):
            return False
        hay = _fold(fact)
        return any(isinstance(e, str) and _fold(e) in hay for e in value)
    return False


def eval_condition(node: Any, facts: Mapping[str, Any]) -> bool:
    if not isinstance(node, dict):
        return False
    if "all" in node:
        children = node["all"]
        return isinstance(children, list) and all(eval_condition(c, facts) for c in children)
    if "any" in node:
        children = node["any"]
        return isinstance(children, list) and any(eval_condition(c, facts) for c in children)
    if "not" in node:
        return not eval_condition(node["not"], facts)
    if "fact" in node and "op" in node:
        return eval_leaf(facts.get(node["fact"], MISSING), node["op"], node.get("value"))
    return False


def iter_facts(node: Any) -> Iterator[str]:
    """Every fact name read by a condition, in reading order."""
    if not isinstance(node, dict):
        return
    for key in ("all", "any"):
        if isinstance(node.get(key), list):
            for child in node[key]:
                yield from iter_facts(child)
            return
    if "not" in node:
        yield from iter_facts(node["not"])
        return
    if isinstance(node.get("fact"), str):
        yield node["fact"]


def ruleset_facts(ruleset: Mapping[str, Any]) -> list[str]:
    """Distinct fact names read by the (enabled, compiled) rules, in rule order."""
    seen: dict[str, None] = {}
    for rule in sorted_rules(ruleset):
        for name in iter_facts(rule.get("when")):
            seen.setdefault(name, None)
    return list(seen)


def sorted_rules(ruleset: Mapping[str, Any]) -> list[dict]:
    rules = [r for r in ruleset.get("rules", []) if isinstance(r, dict)]

    def prio(r: dict) -> int:
        p = r.get("priority")
        return p if isinstance(p, int) and not isinstance(p, bool) else 0
    return sorted(rules, key=lambda r: (prio(r), str(r.get("id", ""))))


@dataclass
class Outcome:
    decision: str
    reasons: list[str]
    matched: list[dict] = field(default_factory=list)


def evaluate(ruleset: Mapping[str, Any], facts: Mapping[str, Any], reason_policy: str = "all_matched") -> Outcome:
    matched: list[dict] = []
    for rule in sorted_rules(ruleset):
        if eval_condition(rule.get("when"), facts):
            matched.append(rule)
            if rule.get("stop"):
                break

    if not matched:
        default = ruleset.get("default") or {}
        return Outcome(default.get("decision", "APPROVE"), [default.get("reason", "NONE")], [])

    decision = max((r["then"]["decision"] for r in matched), key=lambda d: SEVERITY.get(d, 0))
    source = matched if reason_policy == "all_matched" else [r for r in matched if r["then"]["decision"] == decision]
    reasons: list[str] = []
    for r in source:
        reason = r["then"].get("reason", "NONE")
        if reason != "NONE" and reason not in reasons:
            reasons.append(reason)
    return Outcome(decision, reasons or ["NONE"], matched)
