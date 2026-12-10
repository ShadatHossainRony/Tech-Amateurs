"""RuleCompiler / RulesetHandle tests with a fake OpenAI client. No network."""

import asyncio
import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import settings as base_settings
from app.rules import schema
from app.rules.compiler import CompileError, RuleCompiler

ROOT = Path(__file__).resolve().parents[2]
FIXTURES_PATH = ROOT / "tests" / "fixtures" / "compiled_rules.json"
FIXTURES = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))["rules"]

TEXT_A = "If the amount is 5000 Taka or more, hold it for the analysts with no fraud reason, and keep checking the rest."
WIRE_A = {"when": {"fact": "event.amount", "undefined_note": "", "op": "gte", "value": 5000},
          "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": False}
TEXT_B = "If the transfer is sent by RTGS, decline it as mule activity, and don't check any further rules."
WIRE_B = {"when": {"fact": "event.rail", "undefined_note": "", "op": "eq", "value": "RTGS"},
          "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False}, "stop": True}


def _resp(content, refusal=None, finish="stop"):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, refusal=refusal),
                                                    finish_reason=finish)])


class FakeClient:
    """answers: text -> list of responses (dict, str, Exception, or callable) consumed in order."""

    def __init__(self, answers=None, delay=0.0, delays=None):
        self.answers = {k: list(v) for k, v in (answers or {}).items()}
        self.delay = delay
        self.delays = delays or {}
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kw):
        self.calls.append(kw)
        user = kw["messages"][1]["content"]
        text = next((t for t in self.answers if user.startswith(t)), None)
        await asyncio.sleep(self.delays.get(text, self.delay))
        if text is None:
            raise AssertionError(f"unexpected text {user[:40]}")
        queue = self.answers[text]
        ans = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(ans, Exception):
            raise ans
        if isinstance(ans, SimpleNamespace):
            return ans
        return _resp(ans if isinstance(ans, str) else json.dumps(ans, ensure_ascii=False))


@pytest.fixture(autouse=True)
def _single_vote(monkeypatch):
    """These tests pin the single-compile path and its exact call counts; voting is tested in test_voting.py."""
    monkeypatch.setenv("NW_COMPILE_VOTES", "1")


@pytest.fixture
def cfg(tmp_path):
    return dataclasses.replace(base_settings, openai_api_key="test", model="gpt-4.1-mini", compiler_mode="llm",
                               rule_fixtures=FIXTURES_PATH, cache_path=tmp_path / "sub" / "cache.jsonl",
                               compile_timeout_s=2.0)


def ruleset(*rules, version="R-1"):
    return {"version": version, "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": i, "priority": p, "enabled": e, "text": t} for i, p, e, t in rules]}


# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_fixtures_mode(cfg):
    cfg = dataclasses.replace(cfg, compiler_mode="fixtures")
    client = FakeClient()
    comp = RuleCompiler(cfg, client=client)
    for fx in FIXTURES:
        assert schema.same_rule(await comp.compile_text(fx["text"]), fx["compiled"])
    with pytest.raises(CompileError):
        await comp.compile_text(TEXT_A)
    assert client.calls == []


@pytest.mark.asyncio
async def test_fixture_text_is_exact_no_normalization(cfg):
    cfg = dataclasses.replace(cfg, compiler_mode="fixtures")
    comp = RuleCompiler(cfg, client=FakeClient())
    with pytest.raises(CompileError):
        await comp.compile_text(FIXTURES[0]["text"] + " ")


@pytest.mark.asyncio
async def test_llm_compile_cache_and_reload(cfg):
    client = FakeClient({TEXT_A: [WIRE_A]})
    comp = RuleCompiler(cfg, client=client)
    out = await comp.compile_text(TEXT_A)
    assert out == {"when": {"fact": "event.amount", "op": "gte", "value": 5000},
                   "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": False}
    await comp.compile_text(TEXT_A)  # memory hit
    assert len(client.calls) == 1
    assert cfg.cache_path.exists()  # folder created
    # a new compiler loads the JSONL cache and never calls the LLM
    client2 = FakeClient()
    comp2 = RuleCompiler(cfg, client=client2)
    assert schema.same_rule(await comp2.compile_text(TEXT_A), out)
    assert client2.calls == []


@pytest.mark.asyncio
async def test_returned_dict_is_a_copy(cfg):
    comp = RuleCompiler(cfg, client=FakeClient({TEXT_A: [WIRE_A]}))
    out = await comp.compile_text(TEXT_A)
    out["when"]["value"] = 1
    assert (await comp.compile_text(TEXT_A))["when"]["value"] == 5000


@pytest.mark.asyncio
async def test_inflight_dedup(cfg):
    client = FakeClient({TEXT_A: [WIRE_A]}, delay=0.05)
    comp = RuleCompiler(cfg, client=client)
    outs = await asyncio.gather(*[comp.compile_text(TEXT_A) for _ in range(5)])
    assert len(client.calls) == 1
    assert all(o == outs[0] for o in outs)


@pytest.mark.asyncio
async def test_request_shape(cfg):
    client = FakeClient({TEXT_A: [WIRE_A]})
    await RuleCompiler(cfg, client=client).compile_text(TEXT_A)
    call = client.calls[0]
    assert call["messages"][1] == {"role": "user", "content": TEXT_A}
    assert call["response_format"]["type"] == "json_schema"
    assert call["response_format"]["json_schema"]["strict"] is True
    assert call["temperature"] == 0 and "seed" in call and "reasoning_effort" not in call
    assert call["timeout"] == cfg.compile_timeout_s


@pytest.mark.asyncio
async def test_reasoning_model_params(cfg):
    cfg = dataclasses.replace(cfg, model="o4-mini")
    client = FakeClient({TEXT_A: [WIRE_A]})
    await RuleCompiler(cfg, client=client).compile_text(TEXT_A)
    call = client.calls[0]
    assert call["reasoning_effort"] == cfg.reasoning_effort
    assert "temperature" not in call and "seed" not in call


@pytest.mark.asyncio
async def test_rejected_param_is_dropped(cfg):
    err = Exception("Unsupported parameter: 'temperature' is not supported with this model.")
    err.status_code = 400
    client = FakeClient({TEXT_A: [err, WIRE_A]})
    comp = RuleCompiler(cfg, client=client)
    await comp.compile_text(TEXT_A)
    assert "temperature" not in client.calls[-1]
    assert "temperature" in comp._dropped_params


@pytest.mark.asyncio
async def test_guard_retry_with_complaint(cfg):
    wrong = json.loads(json.dumps(WIRE_A))
    wrong["when"]["value"] = 500
    client = FakeClient({TEXT_A: [wrong, WIRE_A]})
    out = await RuleCompiler(cfg, client=client).compile_text(TEXT_A)
    assert out["when"]["value"] == 5000
    assert len(client.calls) == 2
    assert "5000" in client.calls[1]["messages"][1]["content"]
    assert client.calls[1]["messages"][0] == client.calls[0]["messages"][0]  # identical system prompt


@pytest.mark.asyncio
async def test_best_candidate_kept_and_not_persisted(cfg):
    wrong = json.loads(json.dumps(WIRE_A))
    wrong["when"]["value"] = 500
    client = FakeClient({TEXT_A: [wrong]})
    comp = RuleCompiler(cfg, client=client)
    res = await comp.compile_detailed(TEXT_A)
    assert res.problems and res.attempts == 2
    assert not cfg.cache_path.exists()


@pytest.mark.asyncio
async def test_outcome_regex_overrides_model(cfg):
    wrong = json.loads(json.dumps(WIRE_B))
    wrong["then"]["decision"] = "HOLD"
    wrong["stop"] = False
    out = await RuleCompiler(cfg, client=FakeClient({TEXT_B: [wrong]})).compile_text(TEXT_B)
    assert out["then"]["decision"] == "DECLINE" and out["stop"] is True


@pytest.mark.asyncio
async def test_refusal_empty_and_invalid_json_fail(cfg):
    for bad in [_resp(None, refusal="I can't help"), _resp(""), _resp("{oops"), _resp("{}", finish="length")]:
        comp = RuleCompiler(cfg, client=FakeClient({TEXT_A: [bad]}))
        with pytest.raises(CompileError):
            await comp.compile_text(TEXT_A)


@pytest.mark.asyncio
async def test_refusal_then_success(cfg):
    client = FakeClient({TEXT_A: [_resp(None, refusal="no"), WIRE_A]})
    out = await RuleCompiler(cfg, client=client).compile_text(TEXT_A)
    assert out["when"]["value"] == 5000


@pytest.mark.asyncio
async def test_missing_key_raises_compile_error(cfg):
    cfg = dataclasses.replace(cfg, openai_api_key=None)
    with pytest.raises(CompileError):
        await RuleCompiler(cfg).compile_text(TEXT_A)


# ---------------------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_ruleset_complete_sorted_and_disabled_skipped(cfg):
    client = FakeClient({TEXT_A: [WIRE_A], TEXT_B: [WIRE_B]})
    comp = RuleCompiler(cfg, client=client)
    rs = ruleset(("R-B", 20, True, TEXT_B), ("R-A2", 10, True, TEXT_A), ("R-A1", 10, True, TEXT_A),
                 ("R-X", 1, False, "a disabled rule that must never be compiled"),
                 ("R-F", 5, True, FIXTURES[2]["text"]))
    comp.prefetch(rs)
    out = await comp.get_ruleset(rs).get(2.0)
    assert out["complete"] is True and out["failed"] == []
    assert [r["id"] for r in out["rules"]] == ["R-F", "R-A1", "R-A2", "R-B"]
    assert set(out["rules"][0]) == {"id", "priority", "when", "then", "stop"}
    assert out["version"] == "R-1" and out["default"] == {"decision": "APPROVE", "reason": "NONE"}
    assert len(client.calls) == 2  # TEXT_A compiled once for two rules; fixture text never sent
    assert all("disabled" not in c["messages"][1]["content"] for c in client.calls)


@pytest.mark.asyncio
async def test_timeout_returns_partial_then_more(cfg):
    client = FakeClient({TEXT_A: [WIRE_A], TEXT_B: [WIRE_B]}, delays={TEXT_A: 0.0, TEXT_B: 0.3})
    comp = RuleCompiler(cfg, client=client)
    rs = ruleset(("R-A", 10, True, TEXT_A), ("R-B", 20, True, TEXT_B))
    comp.prefetch(rs)
    handle = comp.get_ruleset(rs)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    out = await handle.get(0.1)
    assert loop.time() - t0 < 0.25
    assert out["complete"] is False and out["failed"] == ["R-B"]
    assert [r["id"] for r in out["rules"]] == ["R-A"]
    out2 = await handle.get(1.0)  # compile kept running in the background
    assert out2["complete"] is True and [r["id"] for r in out2["rules"]] == ["R-A", "R-B"]
    assert len(client.calls) == 2


@pytest.mark.asyncio
async def test_zero_timeout_does_not_wait(cfg):
    client = FakeClient({TEXT_A: [WIRE_A]}, delay=0.2)
    comp = RuleCompiler(cfg, client=client)
    out = await comp.get_ruleset(ruleset(("R-A", 1, True, TEXT_A))).get(0)
    assert out["complete"] is False and out["failed"] == ["R-A"]


@pytest.mark.asyncio
async def test_failed_rule_reported_others_work(cfg):
    cfg = dataclasses.replace(cfg, compiler_mode="fixtures")
    comp = RuleCompiler(cfg, client=FakeClient())
    rs = ruleset(("R-1", 1, True, FIXTURES[0]["text"]), ("R-2", 2, True, "unknown text"))
    out = await comp.get_ruleset(rs).get(1.0)
    assert out["failed"] == ["R-2"] and out["complete"] is False
    assert [r["id"] for r in out["rules"]] == ["R-1"]


@pytest.mark.asyncio
async def test_get_never_raises_on_garbage(cfg):
    comp = RuleCompiler(cfg, client=FakeClient())
    for bad in [{}, {"rules": None}, {"rules": [{"id": "x", "enabled": True}]}]:
        out = await comp.get_ruleset(bad).get(0.1)
        assert set(out) == {"version", "default", "rules", "complete", "failed"}
    comp.prefetch(None)  # never raises


@pytest.mark.asyncio
async def test_llm_errors_fail_cleanly_with_backoff(cfg):
    client = FakeClient({TEXT_A: [TimeoutError("slow")]})
    comp = RuleCompiler(cfg, client=client)
    with pytest.raises(CompileError):
        await comp.compile_text(TEXT_A)
    n = len(client.calls)
    assert n == comp.attempts
    out = await comp.get_ruleset(ruleset(("R-A", 1, True, TEXT_A))).get(0.5)
    assert out["failed"] == ["R-A"]
    assert len(client.calls) == n  # backing off, no new LLM storm


def test_chosen_model_is_treated_as_reasoning(cfg):
    """The team chose gpt-5.4-mini (19:37): it must get reasoning_effort, not temperature/seed."""
    comp = RuleCompiler(dataclasses.replace(cfg, model="gpt-5.4-mini"), client=FakeClient())
    assert comp._is_reasoning()
    p = comp._params("x", None)
    assert p["reasoning_effort"] == cfg.reasoning_effort and "temperature" not in p and "seed" not in p
    assert not RuleCompiler(dataclasses.replace(cfg, model="gpt-4.1"), client=FakeClient())._is_reasoning()
