"""Operators, strict typing, missing semantics, ruleset order, stop and severity (RL §1.2–1.4)."""

from app.rules.engine import MISSING, eval_condition, eval_leaf, evaluate


def test_missing_and_null_are_false_even_for_neq_and_not_in():
    for op, value in [("eq", 1), ("neq", 1), ("gt", 0), ("in", [1]), ("not_in", [1]), ("contains_any", ["a"])]:
        assert not eval_leaf(MISSING, op, value)
        assert not eval_leaf(None, op, value)
    assert eval_condition({"not": {"fact": "f.x", "op": "neq", "value": 1}}, {})


def test_is_missing():
    assert eval_leaf(MISSING, "is_missing", None)
    assert eval_leaf(None, "is_missing", None)
    assert not eval_leaf(0, "is_missing", None)
    assert not eval_leaf("", "is_missing", None)


def test_booleans_are_not_numbers():
    assert not eval_leaf(True, "eq", 1)
    assert not eval_leaf(1, "eq", True)
    assert not eval_leaf(True, "gte", 1)
    assert not eval_leaf(1, "neq", True)          # type mismatch -> false, not "not equal"
    assert eval_leaf(True, "eq", True)
    assert eval_leaf(False, "neq", True)


def test_strings_are_exact_and_typed():
    assert not eval_leaf("Cash", "eq", "cash")
    assert not eval_leaf("7000", "eq", 7000)
    assert eval_leaf("7000", "eq", "7000")
    assert not eval_leaf("7000", "gt", 10)


def test_numeric_comparisons_and_big_ints():
    assert eval_leaf(50000, "gte", 50000) and not eval_leaf(49999, "gte", 50000)
    assert eval_leaf(60, "lte", 60) and not eval_leaf(61, "lte", 60)
    assert eval_leaf(2**40, "gt", 2**39) and eval_leaf(-6, "lt", -5)


def test_in_and_not_in():
    assert eval_leaf(5, "in", [1, 5]) and not eval_leaf("5", "in", [5])
    assert eval_leaf(5, "not_in", ["5"]) and not eval_leaf(5, "not_in", [5])
    assert not eval_leaf("x", "in", []) and eval_leaf("x", "not_in", [])


def test_contains_any_nfc_lowercase_and_empty_string():
    assert eval_leaf("CASH Out", "contains_any", ["cash"])
    assert eval_leaf("Café", "contains_any", ["CAFÉ"])       # NFC on both sides
    assert eval_leaf("টাকা পাঠাও", "contains_any", ["পাঠাও"])
    assert eval_leaf("anything", "contains_any", [""])
    assert not eval_leaf("abc", "contains_any", [])
    assert not eval_leaf(123, "contains_any", ["1"])


def test_empty_groups():
    assert eval_condition({"all": []}, {})
    assert not eval_condition({"any": []}, {})


def _rule(rid, prio, decision, reason, match=True, stop=False, freeze=False):
    return {"id": rid, "priority": prio,
            "when": {"fact": "f.x", "op": "eq", "value": 1 if match else 2},
            "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


def _rs(*rules, default=("APPROVE", "NONE")):
    return {"default": {"decision": default[0], "reason": default[1]}, "rules": list(rules)}


FACTS = {"f.x": 1}


def test_default_when_nothing_matches():
    out = evaluate(_rs(_rule("R1", 10, "HOLD", "ACCOUNT_TAKEOVER", match=False), default=("HOLD", "NONE")), FACTS)
    assert (out.decision, out.reasons, out.matched) == ("HOLD", ["NONE"], [])


def test_most_severe_wins_and_reasons_in_evaluation_order():
    rs = _rs(_rule("R2", 20, "HOLD", "ACCOUNT_TAKEOVER"), _rule("R1", 10, "DECLINE", "MULE_ACTIVITY"))
    out = evaluate(rs, FACTS)
    assert out.decision == "DECLINE"
    assert [r["id"] for r in out.matched] == ["R1", "R2"]
    assert out.reasons == ["MULE_ACTIVITY", "ACCOUNT_TAKEOVER"]
    assert evaluate(rs, FACTS, "final_decision_only").reasons == ["MULE_ACTIVITY"]


def test_stop_only_when_matching_and_ties_by_id():
    rs = _rs(_rule("R-B", 10, "HOLD", "CARD_TESTING", stop=True), _rule("R-A", 10, "APPROVE", "NONE"),
             _rule("R-C", 5, "DECLINE", "MULE_ACTIVITY", match=False, stop=True))
    out = evaluate(rs, FACTS)
    assert [r["id"] for r in out.matched] == ["R-A", "R-B"]
    assert out.decision == "HOLD"
    assert out.reasons == ["CARD_TESTING"]                 # NONE dropped when a real reason exists


def test_only_none_reasons_report_none():
    out = evaluate(_rs(_rule("R1", 10, "APPROVE", "NONE")), FACTS)
    assert (out.decision, out.reasons) == ("APPROVE", ["NONE"])


def test_duplicate_reasons_reported_once():
    rs = _rs(_rule("R1", 10, "HOLD", "ACCOUNT_TAKEOVER"), _rule("R2", 20, "DECLINE", "ACCOUNT_TAKEOVER"))
    assert evaluate(rs, FACTS).reasons == ["ACCOUNT_TAKEOVER"]
