import json
from pathlib import Path

import pytest

from app.rules import schema
from app.rules.keywords import ALL_KEYWORDS

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = json.loads((ROOT / "tests" / "fixtures" / "compiled_rules.json").read_text(encoding="utf-8"))["rules"]


def leaf(fact, op, value, note=""):
    return {"fact": fact, "undefined_note": note, "op": op, "value": value}


def wire(when, decision="HOLD", reason="NONE", freeze=False, stop=False):
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


def test_schema_is_strict_shaped():
    s = schema.RESPONSE_SCHEMA
    assert schema.RESPONSE_FORMAT["json_schema"]["strict"] is True

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(s)
    facts = s["$defs"]["leaf"]["properties"]["fact"]["enum"]
    assert set(facts) == set(ALL_KEYWORDS) | {"UNDEFINED"}
    json.dumps(s)  # serializable


@pytest.mark.parametrize("fx", FIXTURES, ids=lambda f: f["source"][:20])
def test_fixtures_are_valid(fx):
    assert schema.validate(fx["compiled"]) == []


def test_from_llm_converts_undefined_and_is_missing():
    out = schema.from_llm(wire({"all": [
        leaf("UNDEFINED", "gte", 3, "failed logins in the 35 minutes before"),
        leaf("event.memo", "is_missing", "ignored"),
        {"not": leaf("event.rail", "eq", "RTGS")},
    ]}))
    assert out["when"]["all"][0] == {"fact": "UNDEFINED:failed logins in the 35 minutes before", "op": "gte",
                                     "value": 3}
    assert out["when"]["all"][1] == {"fact": "event.memo", "op": "is_missing", "value": None}
    assert out["when"]["all"][2] == {"not": {"fact": "event.rail", "op": "eq", "value": "RTGS"}}
    assert set(out) == {"when", "then", "stop"}


def test_from_llm_unknown_fact_becomes_undefined():
    out = schema.from_llm(wire(leaf("f.risk_score", "gt", 5)))
    assert out["when"]["fact"] == "UNDEFINED:f.risk_score"


@pytest.mark.parametrize("bad_leaf", [
    leaf("event.amount", "gte", True),       # bool is not a number
    leaf("event.amount", "gte", "5"),
    leaf("event.amount", "gte", 5.0),
    leaf("event.rail", "in", "RTGS"),
    leaf("event.memo", "contains_any", ["a", 1]),
    leaf("event.rail", "eq", ["RTGS"]),
    leaf("event.rail", "like", "RTGS"),
])
def test_type_checks(bad_leaf):
    with pytest.raises(schema.SchemaError):
        schema.from_llm(wire(bad_leaf))


def test_empty_groups_and_lists_are_valid():
    out = schema.from_llm(wire({"all": [{"all": []}, leaf("event.rail", "in", [])]}))
    assert out["when"] == {"all": [{"all": []}, {"fact": "event.rail", "op": "in", "value": []}]}


def test_depth_limit():
    node = leaf("event.amount", "gt", 1)
    for _ in range(schema.MAX_DEPTH):
        node = {"not": node}
    errors = schema.validate({"when": schema._cond_from_llm(node),
                              "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": False})
    assert any("deeper" in e for e in errors)


def test_parse_llm_text_failures():
    for bad in ["", "   ", "{not json", "[]", '{"when": {}}']:
        with pytest.raises(schema.SchemaError):
            schema.parse_llm_text(bad)


def test_canonical_keeps_types():
    a = {"when": {"fact": "counterparty.is_new", "op": "eq", "value": True},
         "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": False}
    b = json.loads(json.dumps(a))
    b["when"]["value"] = 1
    assert a == b  # Python: True == 1, which is why exact comparison must use the canonical text
    assert not schema.same_rule(a, b)
    assert schema.canonical(a) == schema.canonical(json.loads(json.dumps(a)))


def test_same_rule_ignores_undefined_note():
    a = {"when": {"fact": "UNDEFINED:risk score", "op": "gt", "value": 5},
         "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": False}
    b = json.loads(json.dumps(a))
    b["when"]["fact"] = "UNDEFINED:the customer's risk score"
    assert schema.same_rule(a, b)
    assert schema.canonical(a) != schema.canonical(b)


def test_bangla_kept():
    out = schema.from_llm(wire(leaf("event.memo", "contains_any", ["জরুরি", " Cash "])))
    assert out["when"]["value"] == ["জরুরি", " Cash "]
    assert "জরুরি" in schema.canonical(out)
