"""Deterministic cross-checks run after schema validation (BRIEF §4.3).

`check(text, compiled)` returns a GuardResult:
  * compiled  : the candidate with the outcome corrected by the regex where the text is unambiguous
  * problems  : guard failures (numbers, quoted strings, structure); empty means the candidate passed
  * notes     : what was corrected (for the log)
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from app.rules import schema
from app.rules.keywords import ALL_KEYWORDS, UNDEFINED_PREFIX

log = logging.getLogger("nightwatch.compiler.guards")

# Double-quoted strings, straight or curly. Apostrophes (' and ’) are not quotes.
_QUOTED = re.compile(r'"([^"]*)"|“([^”]*)”')
_INT = re.compile(r"(?<![\w.])(-?\d+)(?!\w)")
_WINDOW = re.compile(r"_(\d+)m(?:_|$)")
# numbers that are part of a keyword's meaning besides its window (filters), so a text naming them is fine
_KEYWORD_NUMBERS = {"f.small_card_10m": {100}, "f.dev_big_60m": {10000}}

_APOS = r"['’]"
_DECISION_WORDS = {
    "APPROVE": r"\bapprov(?:e|es|ed|ing)\b",
    "HOLD": r"\b(?:hold|holds|holding|held)\b",
    "DECLINE": r"\bdeclin(?:e|es|ed|ing)\b",
}
_REASON_WORDS = {
    "ACCOUNT_TAKEOVER": r"\baccount takeovers?\b",
    "MULE_ACTIVITY": r"\bmule activity\b",
    "SOCIAL_ENGINEERING_SCAM": r"\bsocial engineering scams?\b",
    "CARD_TESTING": r"\bcard testing\b",
    "DORMANT_REACTIVATION": r"\bdormant reactivations?\b",
    "NONE": r"\bno fraud reason\b",
}
_FREEZE = re.compile(r"\b(?:freez(?:e|es|ing)|froze|frozen)\s+(?:the|their|this|that)\s+account\b", re.I)
_STOP = re.compile(rf"\b(?:don{_APOS}t|do not|does not|doesn{_APOS}t|never)\s+check\s+any\s+(?:further|more)\s+rules\b"
                   r"|\bno further rules\b", re.I)
_CONTINUE = re.compile(r"\bkeep(?:s|ing)?\s+checking\b|\bcheck(?:ing)?\s+the\s+rest\b", re.I)


@dataclass
class GuardResult:
    compiled: dict
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def strip_quoted(text: str) -> str:
    return _QUOTED.sub(" ", text)


def quoted_strings(text: str) -> list[str]:
    return [m.group(1) if m.group(1) is not None else m.group(2) for m in _QUOTED.finditer(text)]


def text_integers(text: str) -> list[int]:
    return [int(m) for m in _INT.findall(strip_quoted(text))]


# ---------------------------------------------------------------------------------------------------------------
# Outcome regex
# ---------------------------------------------------------------------------------------------------------------
def outcome_from_text(text: str) -> dict[str, Any]:
    """Each part maps to its single value when the text is unambiguous; ambiguous or absent parts are left out.
    freeze is True when "freeze the account" is said and False otherwise (RL: "otherwise nothing is said")."""
    bare = strip_quoted(text)
    found: dict[str, Any] = {}
    decisions = {d for d, rx in _DECISION_WORDS.items() if re.search(rx, bare, re.I)}
    if len(decisions) == 1:
        found["decision"] = decisions.pop()
    reasons = {r for r, rx in _REASON_WORDS.items() if re.search(rx, bare, re.I)}
    if len(reasons) == 1:
        found["reason"] = reasons.pop()
    found["freeze"] = bool(_FREEZE.search(bare))
    stop, cont = bool(_STOP.search(bare)), bool(_CONTINUE.search(bare))
    if stop != cont:
        found["stop"] = stop
    return found


def check_outcome(text: str, compiled: dict) -> tuple[dict, list[str]]:
    want = outcome_from_text(text)
    then = dict(compiled["then"])
    stop = compiled["stop"]
    notes: list[str] = []
    for part in ("decision", "reason", "freeze"):
        if part in want and then.get(part) != want[part]:
            notes.append(f"outcome {part}: model said {then.get(part)!r}, text says {want[part]!r}")
            then[part] = want[part]
    if then["freeze"] and then["decision"] != "DECLINE":
        notes.append("freeze dropped: only DECLINE rules freeze")
        then["freeze"] = False
    if "stop" in want and stop != want["stop"]:
        notes.append(f"outcome stop: model said {stop!r}, text says {want['stop']!r}")
        stop = want["stop"]
    return {**compiled, "then": then, "stop": stop}, notes


# ---------------------------------------------------------------------------------------------------------------
# Numbers and quoted strings
# ---------------------------------------------------------------------------------------------------------------
def _leaves(node: Any):
    if isinstance(node, dict):
        if "fact" in node:
            yield node
        for k in ("all", "any"):
            for c in node.get(k, []) if isinstance(node.get(k), list) else []:
                yield from _leaves(c)
        if "not" in node:
            yield from _leaves(node["not"])


def _values(compiled: dict) -> tuple[set, set, set]:
    """(ints, strings, windows) used by the condition."""
    ints: set[int] = set()
    strings: set[str] = set()
    windows: set[int] = set()
    for leaf in _leaves(compiled.get("when")):
        v = leaf.get("value")
        items = v if isinstance(v, list) else [v]
        for x in items:
            if isinstance(x, int) and not isinstance(x, bool):
                ints.add(x)
            elif isinstance(x, str):
                strings.add(x)
        fact = leaf.get("fact")
        if isinstance(fact, str) and fact in ALL_KEYWORDS:
            m = _WINDOW.search(fact)
            if m:
                windows.add(int(m.group(1)))
            windows.update(_KEYWORD_NUMBERS.get(fact, ()))
        elif isinstance(fact, str) and fact.startswith(UNDEFINED_PREFIX):
            # an undefined concept may carry its own number ("failed logins in the 35 minutes before")
            windows.update(int(n) for n in _INT.findall(fact[len(UNDEFINED_PREFIX):]))
    return ints, strings, windows


def check_numbers(text: str, compiled: dict) -> list[str]:
    ints, strings, windows = _values(compiled)
    # numbers inside plain-word enum values count too ("aged 60 or more" -> "60+", age band "18-25"),
    # but not inside values that came from quoted text: 'the string "7000"' does not account for a bare 7000
    quoted = set(quoted_strings(text))
    in_strings = {int(n) for s in strings - quoted for n in re.findall(r"\d+", s)}
    problems = []
    for n in text_integers(text):
        if n in ints or n in windows or (n >= 0 and n in in_strings):
            continue
        problems.append(f"the number {n} in the text is not used by the condition")
    return problems


def check_quoted(text: str, compiled: dict) -> list[str]:
    _, strings, _ = _values(compiled)
    return [f'the quoted text "{q}" must appear exactly as a string value'
            for q in quoted_strings(text) if q not in strings]


def check_structure(compiled: dict) -> list[str]:
    problems = schema.validate(compiled)
    if schema.depth(compiled.get("when")) > schema.MAX_DEPTH:
        problems.append(f"condition deeper than {schema.MAX_DEPTH}")
    return problems


def check(text: str, compiled: dict) -> GuardResult:
    compiled = schema.normalize_facts(compiled)
    problems = check_structure(compiled)
    if problems:
        return GuardResult(compiled, problems, [])
    compiled, notes = check_outcome(text, compiled)
    problems = check_numbers(text, compiled) + check_quoted(text, compiled)
    for n in notes:
        log.warning("guard override: %s", n)
    return GuardResult(compiled, problems, notes)


def undefined_count(compiled: dict) -> int:
    return sum(1 for leaf in _leaves(compiled.get("when"))
               if isinstance(leaf.get("fact"), str) and leaf["fact"].startswith(UNDEFINED_PREFIX))
