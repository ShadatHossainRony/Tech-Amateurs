"""Compiler voting: two compiles compared by meaning; a third breaks a disagreement (no network)."""

import dataclasses

import pytest

from app.rules.compiler import RuleCompiler, vote_key
from tests.unit.test_compiler import FIXTURES_PATH, TEXT_A, WIRE_A, FakeClient
from app.config import settings as base_settings

L = lambda f, o, v: {"fact": f, "op": o, "value": v}  # noqa: E731


def rule(when, decision="HOLD", reason="NONE", freeze=False, stop=False):
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


# ---- the meaning comparison ----------------------------------------------------------------------------------

def test_equivalent_forms_share_a_vote_key():
    seg_in = rule(L("event.customer.segment", "in", ["STUDENT", "ELDERLY"]))
    same = [
        rule({"any": [L("event.customer.segment", "eq", "ELDERLY"), L("event.customer.segment", "eq", "STUDENT")]}),
        rule({"any": [L("event.customer.segment", "in", ["ELDERLY", "STUDENT"])]}),          # one-child group
        rule({"not": {"not": L("event.customer.segment", "in", ["STUDENT", "ELDERLY"])}}),
    ]
    for other in same:
        assert vote_key(other) == vote_key(seg_in)
    assert vote_key(rule(L("event.rail", "in", ["RTGS"]))) == vote_key(rule(L("event.rail", "eq", "RTGS")))
    a, b = L("event.amount", "gte", 10), L("f.out_count_10m", "gte", 1)
    assert vote_key(rule({"all": [a, {"all": [b]}]})) == vote_key(rule({"all": [b, a]}))
    assert vote_key(rule(L("UNDEFINED:risk score", "gt", 80))) == vote_key(rule(L("UNDEFINED:the risk", "gt", 80)))
    assert vote_key(rule(L("event.amount", "gte", 1), freeze=True)) == vote_key(rule(L("event.amount", "gte", 1)))


def test_real_differences_get_different_vote_keys():
    base = rule(L("event.amount", "gte", 5000))
    for other in (rule(L("event.amount", "gt", 5000)), rule(L("event.amount", "gte", 500)),
                  rule(L("f.out_sum_30m", "gte", 5000)), rule(L("event.amount", "gte", "5000")),
                  rule(L("event.amount", "gte", 5000), decision="DECLINE"),
                  rule(L("event.amount", "gte", 5000), stop=True),
                  rule(L("event.amount", "gte", 5000), reason="MULE_ACTIVITY"),
                  rule({"any": [L("event.amount", "gte", 5000), L("event.rail", "eq", "RTGS")]})):
        assert vote_key(other) != vote_key(base)
    declined = rule(L("event.amount", "gte", 1), decision="DECLINE")
    assert vote_key(declined) != vote_key({**declined, "then": {**declined["then"], "freeze": True}})
    assert vote_key(rule(L("x", "not_in", ["A"]))) != vote_key(rule(L("x", "neq", "A")))   # not equivalent


# ---- voting through the compiler -----------------------------------------------------------------------------

@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("NW_COMPILE_VOTES", "2")
    return dataclasses.replace(base_settings, openai_api_key="test", model="gpt-4.1-mini", compiler_mode="llm",
                               rule_fixtures=FIXTURES_PATH, cache_path=tmp_path / "cache.jsonl", compile_timeout_s=2.0)


WIRE_A_WRONG = {**WIRE_A, "when": {**WIRE_A["when"], "op": "gt"}}     # a plausible mistranslation


async def test_two_agreeing_votes_need_two_calls(cfg):
    client = FakeClient({TEXT_A: [WIRE_A]})
    res = await RuleCompiler(cfg, client=client).compile_detailed(TEXT_A)
    assert len(client.calls) == 2 and res.compiled["when"]["op"] == "gte" and res.votes == "2/2"


async def test_a_disagreement_is_settled_by_a_third_vote(cfg):
    client = FakeClient({TEXT_A: [WIRE_A, WIRE_A_WRONG, WIRE_A]})
    res = await RuleCompiler(cfg, client=client).compile_detailed(TEXT_A)
    assert len(client.calls) == 3
    assert res.compiled["when"] == {"fact": "event.amount", "op": "gte", "value": 5000}
    assert res.votes == "2/3"


async def test_voting_can_be_switched_off(cfg, monkeypatch):
    monkeypatch.setenv("NW_COMPILE_VOTES", "1")
    client = FakeClient({TEXT_A: [WIRE_A]})
    await RuleCompiler(cfg, client=client).compile_detailed(TEXT_A)
    assert len(client.calls) == 1


def test_prompt_says_which_countries_are_defined():
    """Without this line gpt-5.4-mini marked "the merchant's country" UNDEFINED in 7 of 10 compiles."""
    from app.rules.prompt import SYSTEM_PROMPT
    assert "the merchant's country IS defined (event.merchant.country" in SYSTEM_PROMPT
    assert "event.source_country" in SYSTEM_PROMPT
