"""Structured-output JSON schema, conversion to the compiled format, validation and canonical form.

Compiled format (BRIEF §3.2):
    {"when": Condition, "then": {"decision", "reason", "freeze"}, "stop": bool}
    Condition = {"fact", "op", "value"} | {"all": [...]} | {"any": [...]} | {"not": Condition}

The LLM answers in a slightly different "wire" shape (strict mode needs every property required and
cannot express "UNDEFINED:<free text>" in an enum), so `from_llm()` converts it.
"""

from __future__ import annotations

import json
from typing import Any

from app.rules.keywords import ALL_KEYWORDS, DECISIONS, OPERATORS, REASONS, UNDEFINED_PREFIX

MAX_DEPTH = 6
NUMERIC_OPS = ("gt", "gte", "lt", "lte")
LIST_OPS = ("in", "not_in")
SCALAR_OPS = ("eq", "neq")

# ---------------------------------------------------------------------------------------------------------------
# Strict JSON schema for OpenAI Structured Outputs
# ---------------------------------------------------------------------------------------------------------------
_SCALAR = [{"type": "integer"}, {"type": "string"}, {"type": "boolean"}]


def build_response_schema() -> dict:
    fact_enum = sorted(ALL_KEYWORDS) + ["UNDEFINED"]
    leaf = {
        "type": "object",
        "properties": {
            "fact": {"type": "string", "enum": fact_enum},
            "undefined_note": {
                "type": "string",
                "description": "Only when fact is UNDEFINED: a short description of what the text named. "
                               "Otherwise the empty string.",
            },
            "op": {"type": "string", "enum": list(OPERATORS)},
            "value": {
                "anyOf": [*_SCALAR, {"type": "null"}, {"type": "array", "items": {"anyOf": list(_SCALAR)}}],
            },
        },
        "required": ["fact", "undefined_note", "op", "value"],
        "additionalProperties": False,
    }

    def group(key: str) -> dict:
        return {
            "type": "object",
            "properties": {key: {"type": "array", "items": {"$ref": "#/$defs/condition"}}},
            "required": [key],
            "additionalProperties": False,
        }

    not_node = {
        "type": "object",
        "properties": {"not": {"$ref": "#/$defs/condition"}},
        "required": ["not"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "when": {"$ref": "#/$defs/condition"},
            "then": {
                "type": "object",
                "properties": {
                    "decision": {"type": "string", "enum": list(DECISIONS)},
                    "reason": {"type": "string", "enum": list(REASONS)},
                    "freeze": {"type": "boolean"},
                },
                "required": ["decision", "reason", "freeze"],
                "additionalProperties": False,
            },
            "stop": {"type": "boolean"},
        },
        "required": ["when", "then", "stop"],
        "additionalProperties": False,
        "$defs": {
            "condition": {"anyOf": [{"$ref": "#/$defs/leaf"}, {"$ref": "#/$defs/all"},
                                    {"$ref": "#/$defs/any"}, {"$ref": "#/$defs/not"}]},
            "leaf": leaf,
            "all": group("all"),
            "any": group("any"),
            "not": not_node,
        },
    }


RESPONSE_SCHEMA: dict = build_response_schema()
RESPONSE_FORMAT: dict = {
    "type": "json_schema",
    "json_schema": {"name": "compiled_rule", "strict": True, "schema": RESPONSE_SCHEMA},
}


class SchemaError(ValueError):
    """The candidate is not a valid compiled rule."""


# ---------------------------------------------------------------------------------------------------------------
# Wire format -> compiled format
# ---------------------------------------------------------------------------------------------------------------
def _undefined(note: Any) -> str:
    note = " ".join(str(note or "").split()) or "unspecified"
    return UNDEFINED_PREFIX + note


def _cond_from_llm(node: Any) -> Any:
    if not isinstance(node, dict):
        return node  # validate() reports it
    if "fact" in node:
        fact = node.get("fact")
        if fact == "UNDEFINED" or (isinstance(fact, str) and fact.startswith(UNDEFINED_PREFIX)):
            fact = _undefined(node.get("undefined_note") or (fact[len(UNDEFINED_PREFIX):] if fact != "UNDEFINED" else ""))
        op = node.get("op")
        value = None if op == "is_missing" else node.get("value")
        return {"fact": fact, "op": op, "value": value}
    if "all" in node and isinstance(node["all"], list):
        return {"all": [_cond_from_llm(c) for c in node["all"]]}
    if "any" in node and isinstance(node["any"], list):
        return {"any": [_cond_from_llm(c) for c in node["any"]]}
    if "not" in node:
        return {"not": _cond_from_llm(node["not"])}
    return node


def from_llm(obj: Any) -> dict:
    """Convert the LLM's wire object to the compiled format and validate it. Raises SchemaError."""
    if not isinstance(obj, dict):
        raise SchemaError("output is not an object")
    then = obj.get("then")
    if not isinstance(then, dict):
        raise SchemaError("missing 'then'")
    compiled = {
        "when": _cond_from_llm(obj.get("when")),
        "then": {"decision": then.get("decision"), "reason": then.get("reason"), "freeze": then.get("freeze")},
        "stop": obj.get("stop"),
    }
    compiled = normalize_facts(compiled)
    errors = validate(compiled)
    if errors:
        raise SchemaError("; ".join(errors))
    return compiled


def parse_llm_text(text: str | None) -> dict:
    if not text or not text.strip():
        raise SchemaError("empty output")
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as e:
        raise SchemaError(f"invalid JSON: {e}") from e
    return from_llm(obj)


# ---------------------------------------------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------------------------------------------
def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_scalar(v: Any) -> bool:
    return v is None or isinstance(v, (bool, str)) or _is_int(v)


def _validate_cond(node: Any, path: str, depth: int, errors: list[str]) -> None:
    if depth > MAX_DEPTH:
        errors.append(f"{path}: nesting deeper than {MAX_DEPTH}")
        return
    if not isinstance(node, dict):
        errors.append(f"{path}: condition is not an object")
        return
    keys = set(node)
    if keys == {"fact", "op", "value"}:
        fact, op, value = node["fact"], node["op"], node["value"]
        if not isinstance(fact, str) or not (fact in ALL_KEYWORDS or fact.startswith(UNDEFINED_PREFIX)):
            errors.append(f"{path}: unknown fact {fact!r}")
        if op not in OPERATORS:
            errors.append(f"{path}: unknown op {op!r}")
            return
        if op in NUMERIC_OPS and not _is_int(value):
            errors.append(f"{path}: {op} needs an integer, got {value!r}")
        elif op in LIST_OPS and not (isinstance(value, list) and all(_is_scalar(x) and x is not None for x in value)):
            errors.append(f"{path}: {op} needs a list of scalars, got {value!r}")
        elif op == "contains_any" and not (isinstance(value, list) and all(isinstance(x, str) for x in value)):
            errors.append(f"{path}: contains_any needs a list of strings, got {value!r}")
        elif op in SCALAR_OPS and not _is_scalar(value):
            errors.append(f"{path}: {op} needs a scalar, got {value!r}")
        elif op == "is_missing" and value is not None:
            errors.append(f"{path}: is_missing value must be null")
        if isinstance(value, float):
            errors.append(f"{path}: float value {value!r}")
        return
    if len(keys) == 1:
        (k,) = keys
        if k in ("all", "any"):
            if not isinstance(node[k], list):
                errors.append(f"{path}.{k}: not a list")
                return
            for i, c in enumerate(node[k]):
                _validate_cond(c, f"{path}.{k}[{i}]", depth + 1, errors)
            return
        if k == "not":
            _validate_cond(node["not"], f"{path}.not", depth + 1, errors)
            return
    errors.append(f"{path}: invalid condition keys {sorted(keys)}")


def validate(compiled: Any) -> list[str]:
    """Return a list of problems (empty if the compiled rule is valid, BRIEF §3.2)."""
    errors: list[str] = []
    if not isinstance(compiled, dict):
        return ["compiled rule is not an object"]
    if set(compiled) != {"when", "then", "stop"}:
        errors.append(f"top-level keys {sorted(compiled)}")
    then = compiled.get("then")
    if not isinstance(then, dict) or set(then) != {"decision", "reason", "freeze"}:
        errors.append("then must have exactly decision, reason, freeze")
    else:
        if then["decision"] not in DECISIONS:
            errors.append(f"bad decision {then['decision']!r}")
        if then["reason"] not in REASONS:
            errors.append(f"bad reason {then['reason']!r}")
        if not isinstance(then["freeze"], bool):
            errors.append("freeze must be a bool")
        # freeze on a non-DECLINE rule is fixed by guards.check_outcome, not rejected here
    if not isinstance(compiled.get("stop"), bool):
        errors.append("stop must be a bool")
    if "when" in compiled:
        _validate_cond(compiled["when"], "when", 1, errors)
    return errors


def depth(node: Any) -> int:
    if isinstance(node, dict):
        if "all" in node or "any" in node:
            kids = node.get("all", node.get("any")) or []
            return 1 + max((depth(c) for c in kids), default=0)
        if "not" in node:
            return 1 + depth(node["not"])
    return 1


def normalize_facts(compiled: dict) -> dict:
    """Any fact name outside the table becomes "UNDEFINED:<name>" (BRIEF §4.3 item 4)."""

    def walk(node: Any) -> Any:
        if not isinstance(node, dict):
            return node
        if "fact" in node:
            fact = node["fact"]
            if isinstance(fact, str) and fact not in ALL_KEYWORDS and not fact.startswith(UNDEFINED_PREFIX):
                node = {**node, "fact": UNDEFINED_PREFIX + fact}
            return node
        out = {}
        for k, v in node.items():
            if k in ("all", "any") and isinstance(v, list):
                out[k] = [walk(c) for c in v]
            elif k == "not":
                out[k] = walk(v)
            else:
                out[k] = v
        return out

    return {**compiled, "when": walk(compiled.get("when"))}


# ---------------------------------------------------------------------------------------------------------------
# Canonical form (exact comparison; note that in Python True == 1, so never compare dicts with ==)
# ---------------------------------------------------------------------------------------------------------------
def _collapse_undefined(node: Any) -> Any:
    if isinstance(node, dict):
        if "fact" in node and isinstance(node["fact"], str) and node["fact"].startswith(UNDEFINED_PREFIX):
            return {**node, "fact": "UNDEFINED"}
        return {k: _collapse_undefined(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_collapse_undefined(x) for x in node]
    return node


def canonical(compiled: Any, collapse_undefined: bool = False) -> str:
    """Canonical JSON text. With collapse_undefined, every "UNDEFINED:<note>" compares equal."""
    obj = _collapse_undefined(compiled) if collapse_undefined else compiled
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def same_rule(a: Any, b: Any) -> bool:
    """Exact match for evaluation: types kept, UNDEFINED notes ignored."""
    return canonical(a, collapse_undefined=True) == canonical(b, collapse_undefined=True)
