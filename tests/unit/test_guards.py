import copy
import json
from pathlib import Path

import pytest

from app.rules import guards

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = json.loads((ROOT / "tests" / "fixtures" / "compiled_rules.json").read_text(encoding="utf-8"))["rules"]


def rule(when, decision="HOLD", reason="NONE", freeze=False, stop=False):
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


@pytest.mark.parametrize("fx", FIXTURES, ids=lambda f: f["source"][:20])
def test_fixtures_pass_all_guards(fx):
    res = guards.check(fx["text"], copy.deepcopy(fx["compiled"]))
    assert res.problems == []
    assert res.notes == []
    assert res.compiled == fx["compiled"]


def test_outcome_regex_on_fixtures():
    assert guards.outcome_from_text(FIXTURES[0]["text"]) == {
        "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True, "stop": True}
    assert guards.outcome_from_text(FIXTURES[2]["text"]) == {
        "decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False, "stop": False}


def test_outcome_regex_wins():
    fx = FIXTURES[0]
    bad = copy.deepcopy(fx["compiled"])
    bad["then"] = {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}
    bad["stop"] = False
    res = guards.check(fx["text"], bad)
    assert res.compiled == fx["compiled"]
    assert len(res.notes) == 4


def test_outcome_ignores_quoted_text_and_curly_apostrophes():
    text = ('If the memo contains any of these, ignoring case: "decline it", "freeze the account", then approve it '
            'with no fraud reason, and don’t check any further rules.')
    assert guards.outcome_from_text(text) == {"decision": "APPROVE", "reason": "NONE", "freeze": False, "stop": True}
    text2 = 'Approve it as card testing when the merchant category is “GROCERY”, and keep checking the rest.'
    assert guards.outcome_from_text(text2) == {"decision": "APPROVE", "reason": "CARD_TESTING", "freeze": False,
                                               "stop": False}


def test_ambiguous_decision_is_left_alone():
    text = "If the amount is 5 or more, hold it as mule activity and decline it, and keep checking the rest."
    out = guards.outcome_from_text(text)
    assert "decision" not in out


def test_freeze_only_on_decline():
    r = rule({"fact": "event.amount", "op": "gte", "value": 5}, decision="HOLD", freeze=True)
    fixed, notes = guards.check_outcome("If the amount is 5 or more, hold it with no fraud reason, and keep "
                                        "checking the rest.", r)
    assert fixed["then"]["freeze"] is False


def test_numbers_guard():
    text = "If the amount is 50000 Taka or more and the balance is -5 or less, approve it with no fraud reason, " \
           "and keep checking the rest."
    good = rule({"all": [{"fact": "event.amount", "op": "gte", "value": 50000},
                         {"fact": "account.balance", "op": "lte", "value": -5}]})
    assert guards.check_numbers(text, good) == []
    bad = rule({"all": [{"fact": "event.amount", "op": "gte", "value": 5000},
                        {"fact": "account.balance", "op": "lte", "value": 5}]})
    probs = guards.check_numbers(text, bad)
    assert len(probs) == 2 and "50000" in probs[0] and "-5" in probs[1]


def test_numbers_guard_windows_and_enum_strings():
    text = "If failed logins in the 45 minutes before this event are 2 or more and the customer is aged 60 or more"
    r = rule({"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                      {"fact": "event.customer.age_band", "op": "eq", "value": "60+"}]})
    assert guards.check_numbers(text, r) == []
    assert guards.check_numbers('the memo is "7000" and the amount is 7000', rule(
        {"fact": "event.memo", "op": "eq", "value": "7000"})) == ["the number 7000 in the text is not used by the "
                                                                 "condition"]


def test_quoted_guard():
    text = 'If the memo contains any of these, ignoring case: "Cash", "জরুরি টাকা", and the category is “GROCERY”'
    assert guards.quoted_strings(text) == ["Cash", "জরুরি টাকা", "GROCERY"]
    good = rule({"all": [{"fact": "event.memo", "op": "contains_any", "value": ["Cash", "জরুরি টাকা"]},
                         {"fact": "event.merchant.category", "op": "eq", "value": "GROCERY"}]})
    assert guards.check_quoted(text, good) == []
    bad = rule({"all": [{"fact": "event.memo", "op": "contains_any", "value": ["cash", "জরুরি টাকা"]},
                        {"fact": "event.merchant.category", "op": "eq", "value": "GROCERY"}]})
    assert len(guards.check_quoted(text, bad)) == 1


def test_structure_guard_and_unknown_fact():
    res = guards.check("If the risk score is 5 or more, hold it with no fraud reason, and keep checking the rest.",
                       rule({"fact": "f.risk_score", "op": "gte", "value": 5}))
    assert res.problems == []
    assert res.compiled["when"]["fact"] == "UNDEFINED:f.risk_score"
    res = guards.check("x", rule({"fact": "event.amount", "op": "gte", "value": True}))
    assert res.problems


def test_text_integers():
    assert guards.text_integers('amount 50000, -5 and "R-12 7000" and B2B and 10.') == [50000, -5, 10]


def test_prompt_examples_pass_schema_and_guards():
    from app.rules import schema
    from app.rules.prompt import EXAMPLES
    for text, out in EXAMPLES:
        res = guards.check(text, schema.parse_llm_text(out))
        assert res.problems == [] and res.notes == [], text


def test_undefined_note_numbers_count():
    text = "If failed logins in the 35 minutes before this event are 3 or more"
    r = rule({"fact": "UNDEFINED:failed logins in the 35 minutes before this event", "op": "gte", "value": 3})
    assert guards.check_numbers(text, r) == []


def test_eval_corpus_is_self_consistent():
    """Every expected answer in the eval corpus is valid and passes the guards unchanged."""
    from app.rules import schema
    lines = (ROOT / "tests" / "compiler_eval" / "corpus.jsonl").read_text(encoding="utf-8").splitlines()
    cases = [json.loads(x) for x in lines if x.strip()]
    assert len(cases) >= 40
    assert len({c["id"] for c in cases}) == len(cases)
    for c in cases:
        assert schema.validate(c["expected"]) == [], c["id"]
        res = guards.check(c["text"], copy.deepcopy(c["expected"]))
        assert res.problems == [] and res.notes == [], c["id"]
        assert schema.same_rule(res.compiled, c["expected"]), c["id"]
