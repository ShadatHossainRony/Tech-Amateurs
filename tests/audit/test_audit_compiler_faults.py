"""Audit: compiler fault injection with a fake OpenAI client, voting ON (NW_COMPILE_VOTES=2). No network.

A failing test here is a FINDING (see audit/HIDDEN_TEST_AUDIT.md), not a broken test.
"""

import asyncio
import dataclasses
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import settings as base_settings
from app.rules.compiler import CompileError, RuleCompiler

ROOT = Path(__file__).resolve().parents[2]
FIXTURES_PATH = ROOT / "tests" / "fixtures" / "compiled_rules.json"
FIXTURES = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))["rules"]

TEXT_A = "If the amount is 5000 Taka or more, hold it for the analysts with no fraud reason, and keep checking the rest."
WIRE_A = {"when": {"fact": "event.amount", "undefined_note": "", "op": "gte", "value": 5000},
          "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": False}
WIRE_A_GT = {**WIRE_A, "when": {**WIRE_A["when"], "op": "gt"}}           # schema-valid, guard-clean, wrong meaning
WIRE_A_BADNUM = {**WIRE_A, "when": {**WIRE_A["when"], "value": 500}}     # guard problem: 5000 not used
TEXT_B = "If the transfer is sent by RTGS, decline it as mule activity, and don't check any further rules."
WIRE_B = {"when": {"fact": "event.rail", "undefined_note": "", "op": "eq", "value": "RTGS"},
          "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False}, "stop": True}
COMPILED_A = {"when": {"fact": "event.amount", "op": "gte", "value": 5000},
              "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": False}


class HTTPErr(Exception):
    def __init__(self, status, msg="boom"):
        super().__init__(f"Error code: {status} - {msg}")
        self.status_code = status


def _resp(content, refusal=None, finish="stop"):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, refusal=refusal),
                                                    finish_reason=finish)])


class FakeClient:
    """answers: text -> list of answers consumed in call order (the last one repeats).
    An answer is a dict (wire JSON), a str (raw content), an Exception, or a SimpleNamespace response."""

    def __init__(self, answers=None, delay=0.0, delays=None):
        self.answers = {k: list(v) for k, v in (answers or {}).items()}
        self.delay = delay
        self.delays = delays or {}
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def n(self, text=None):
        return sum(1 for c in self.calls if text is None or c["messages"][1]["content"].startswith(text))

    async def _create(self, **kw):
        self.calls.append(kw)
        user = kw["messages"][1]["content"]
        text = next((t for t in self.answers if user.startswith(t)), None)
        if text is None:
            raise AssertionError(f"unexpected text {user[:40]}")
        queue = self.answers[text]
        ans = queue.pop(0) if len(queue) > 1 else queue[0]
        await asyncio.sleep(self.delays.get(text, self.delay))
        if isinstance(ans, Exception):
            raise ans
        if isinstance(ans, SimpleNamespace):
            return ans
        return _resp(ans if isinstance(ans, str) else json.dumps(ans, ensure_ascii=False))


@pytest.fixture(autouse=True)
def _voting_on(monkeypatch):
    monkeypatch.setenv("NW_COMPILE_VOTES", "2")
    monkeypatch.delenv("NW_COMPILE_ATTEMPTS", raising=False)
    monkeypatch.delenv("NW_COMPILE_FAIL_BACKOFF_S", raising=False)


@pytest.fixture
def cfg(tmp_path):
    return dataclasses.replace(base_settings, openai_api_key="test", model="gpt-4.1-mini", compiler_mode="llm",
                               rule_fixtures=FIXTURES_PATH, cache_path=tmp_path / "cache.jsonl",
                               compile_timeout_s=2.0)


def ruleset(*rules, version="R-1"):
    return {"version": version, "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": i, "priority": p, "enabled": e, "text": t} for i, p, e, t in rules]}


def cache_lines(cfg):
    p = Path(cfg.cache_path)
    return p.read_text(encoding="utf-8").splitlines() if p.exists() else []


async def assert_clean_failure(cfg, client, text=TEXT_A):
    comp = RuleCompiler(cfg, client=client)
    with pytest.raises(CompileError):
        await comp.compile_detailed(text)
    h = comp.get_ruleset(ruleset(("R1", 1, True, text)))
    snap = await h.get(1.0)
    assert snap["rules"] == [] and snap["complete"] is False and snap["failed"] == ["R1"]
    assert cache_lines(cfg) == []
    return comp


# ---- 1. every fault class: a clean failure, never an exception out of RulesetHandle.get ----------------------
FAULTS = {
    "http_429": HTTPErr(429, "Rate limit reached"),
    "http_500": HTTPErr(500, "server error"),
    "conn_error": ConnectionError("connection reset"),
    "timeout": TimeoutError("request timed out"),
    "malformed_json": '{"when": {"fact": "event.amount", "op": "gte", ',
    "truncated": _resp(json.dumps(WIRE_A), finish="length"),     # valid JSON but finish_reason=length
    "refusal": _resp(None, refusal="I can't help with that"),
    "wrong_op": {**WIRE_A, "when": {**WIRE_A["when"], "op": "between"}},
    "str_value_for_gte": {**WIRE_A, "when": {**WIRE_A["when"], "value": "5000"}},
    "bool_value_for_gte": {**WIRE_A, "when": {**WIRE_A["when"], "value": True}},
    "bad_reason": {**WIRE_A, "then": {**WIRE_A["then"], "reason": "FRAUD"}},
    "freeze_on_hold_str": {**WIRE_A, "then": {**WIRE_A["then"], "freeze": "yes"}},
    "empty": "",
    "not_object": "[1, 2, 3]",
}


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", list(FAULTS))
async def test_persistent_fault_is_a_clean_failure(cfg, fault):
    client = FakeClient({TEXT_A: [FAULTS[fault]]})
    await assert_clean_failure(cfg, client)
    # bounded: 3 votes x 2 attempts at most
    assert client.n() <= 6


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", list(FAULTS))
async def test_one_bad_vote_then_good_votes_give_the_valid_rule(cfg, fault):
    # vote 1 attempt 1 hits the fault; every later call is valid
    client = FakeClient({TEXT_A: [FAULTS[fault], WIRE_A]})
    comp = RuleCompiler(cfg, client=client)
    res = await comp.compile_detailed(TEXT_A)
    assert res.compiled == COMPILED_A and not res.problems
    snap = await comp.get_ruleset(ruleset(("R1", 1, True, TEXT_A))).get(1.0)
    assert snap["complete"] is True and snap["rules"][0]["when"] == COMPILED_A["when"]


@pytest.mark.asyncio
async def test_unknown_fact_becomes_undefined_never_a_live_leaf(cfg):
    """By design (normalize_facts) an unknown fact name becomes "UNDEFINED:<name>", i.e. a leaf that never matches;
    it is NOT retried and NOT flagged by the guards (CMP-06, P3)."""
    bad = {**WIRE_A, "when": {**WIRE_A["when"], "fact": "event.amount_usd"}}
    client = FakeClient({TEXT_A: [bad]})
    comp = RuleCompiler(cfg, client=client)
    res = await comp.compile_detailed(TEXT_A)
    assert res.compiled["when"]["fact"] == "UNDEFINED:event.amount_usd"
    assert client.n() == 2 and not res.problems


@pytest.mark.asyncio
async def test_400_schema_rejection_falls_back_to_json_mode_once(cfg):
    client = FakeClient({TEXT_A: [HTTPErr(400, "Invalid schema for response_format"), WIRE_A]})
    comp = RuleCompiler(cfg, client=client)
    res = await comp.compile_detailed(TEXT_A)
    assert res.compiled == COMPILED_A
    assert comp._json_mode is True
    assert client.calls[-1]["response_format"] == {"type": "json_object"}


# ---- 2. no partially valid rule activated ---------------------------------------------------------------------
@pytest.mark.asyncio
async def test_guard_problem_candidate_with_failed_votes_is_activated(cfg):
    """Observation: a candidate with a guard problem (5000 -> 500) wins when every other vote fails; it IS activated
    (only the JSONL write is skipped). Recorded as CMP-04, not asserted as a bug."""
    client = FakeClient({TEXT_A: [WIRE_A_BADNUM, HTTPErr(500), WIRE_A_BADNUM, HTTPErr(500)]})
    comp = RuleCompiler(cfg, client=client)
    res = await comp.compile_detailed(TEXT_A)
    assert res.problems, "expected the chosen candidate to carry a guard problem"
    snap = await comp.get_ruleset(ruleset(("R1", 1, True, TEXT_A))).get(1.0)
    assert snap["complete"] is True and snap["rules"][0]["when"]["value"] == 500
    assert cache_lines(cfg) == []


@pytest.mark.asyncio
async def test_no_majority_result_is_not_persisted_to_jsonl(cfg):
    """Two clean votes disagree (gte vs gt) and the tie-break vote fails: a 1-vs-1 coin flip. That result must not be
    written to the JSONL cache, or the coin flip becomes permanent across restarts. FINDING CMP-03 if it fails."""
    client = FakeClient({TEXT_A: [WIRE_A, WIRE_A_GT, HTTPErr(500), HTTPErr(500)]})
    comp = RuleCompiler(cfg, client=client)
    res = await comp.compile_detailed(TEXT_A)
    assert res.votes == "1/2"
    assert cache_lines(cfg) == [], f"no-majority compile was cached: {cache_lines(cfg)}"


@pytest.mark.asyncio
async def test_single_surviving_vote_is_not_persisted_to_jsonl(cfg):
    """Votes 2 and 3 fail on transient errors: only one opinion; voting silently degraded to 1/1. FINDING CMP-03."""
    client = FakeClient({TEXT_A: [WIRE_A_GT, HTTPErr(429), HTTPErr(429), HTTPErr(429), HTTPErr(429)]})
    comp = RuleCompiler(cfg, client=client)
    res = await comp.compile_detailed(TEXT_A)
    assert res.votes == "1/1"
    assert cache_lines(cfg) == [], "an unvoted (1/1) compile was cached permanently"


# ---- 3. in-flight dedup / stampede ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_stampede_20_concurrent_compiles_make_two_calls(cfg):
    client = FakeClient({TEXT_A: [WIRE_A]}, delay=0.05)
    comp = RuleCompiler(cfg, client=client)
    rs = ruleset(("R1", 1, True, TEXT_A))
    outs = await asyncio.gather(*(comp.compile_text(TEXT_A) for _ in range(20)),
                                *(comp.get_ruleset(rs).get(2.0) for _ in range(5)))
    assert all(o == COMPILED_A for o in outs[:20])
    assert all(o["complete"] for o in outs[20:])
    assert client.n() == 2


@pytest.mark.asyncio
async def test_stampede_with_disagreement_makes_three_calls(cfg):
    client = FakeClient({TEXT_A: [WIRE_A, WIRE_A_GT, WIRE_A]}, delay=0.05)
    comp = RuleCompiler(cfg, client=client)
    await asyncio.gather(*(comp.compile_text(TEXT_A) for _ in range(20)))
    assert client.n() == 3


# ---- 4. RulesetHandle.get(timeout): on time, partial, later more ----------------------------------------------
@pytest.mark.asyncio
async def test_get_returns_on_time_with_partial_then_more(cfg):
    client = FakeClient({TEXT_A: [WIRE_A], TEXT_B: [WIRE_B]}, delays={TEXT_A: 0.0, TEXT_B: 0.6})
    comp = RuleCompiler(cfg, client=client)
    h = comp.get_ruleset(ruleset(("RA", 2, True, TEXT_A), ("RB", 1, True, TEXT_B)))
    t0 = time.monotonic()
    snap = await h.get(0.2)
    assert time.monotonic() - t0 < 0.35
    assert snap["complete"] is False and snap["failed"] == ["RB"] and [r["id"] for r in snap["rules"]] == ["RA"]
    snap2 = await h.get(2.0)
    assert snap2["complete"] is True and [r["id"] for r in snap2["rules"]] == ["RB", "RA"]


@pytest.mark.asyncio
async def test_get_with_zero_timeout_never_blocks(cfg):
    client = FakeClient({TEXT_A: [WIRE_A]}, delay=1.0)
    h = RuleCompiler(cfg, client=client).get_ruleset(ruleset(("RA", 1, True, TEXT_A)))
    t0 = time.monotonic()
    snap = await h.get(0)
    assert time.monotonic() - t0 < 0.05 and snap["complete"] is False


@pytest.mark.asyncio
async def test_handle_recovers_after_transient_failure(cfg, monkeypatch):
    """The app builds ONE handle per RULES_UPDATE (session.set_ruleset) and calls get() on every money event. A
    transient 429 burst at compile time must not disable the rule for the rest of that ruleset: once the backoff
    has passed, a later get() should retry. FINDING CMP-01 if it fails."""
    monkeypatch.setenv("NW_COMPILE_FAIL_BACKOFF_S", "0.05")
    client = FakeClient({TEXT_A: [HTTPErr(429)] * 6 + [WIRE_A]})
    comp = RuleCompiler(cfg, client=client)
    h = comp.get_ruleset(ruleset(("R1", 1, True, TEXT_A)))
    first = await h.get(1.0)
    assert first["complete"] is False                 # the burst
    await asyncio.sleep(0.1)                          # backoff over, the API is healthy again
    later = await h.get(1.0)
    assert later["complete"] is True, f"rule still failed on the same handle: {later['failed']}"


@pytest.mark.asyncio
async def test_prefetch_failure_poisons_the_live_handle(cfg, monkeypatch):
    """session.submit() prefetches a RULES_UPDATE before its turn; set_ruleset() builds the real handle later. If the
    prefetch compile failed less than NW_COMPILE_FAIL_BACKOFF_S (20 s) earlier, the real handle gets an
    already-failed future and keeps it for the whole ruleset. FINDING CMP-01 if it fails."""
    # Team decision (CMP-01 fix): the backoff also applies to a new handle (it prevents LLM storms, see
    # test_backoff_prevents_storm), so the live handle may start with the prefetch failure; it must RECOVER on the
    # next get() once the backoff has passed, instead of keeping the failure for the whole ruleset.
    monkeypatch.setenv("NW_COMPILE_FAIL_BACKOFF_S", "0.3")
    client = FakeClient({TEXT_A: [HTTPErr(429)] * 6 + [WIRE_A]})
    comp = RuleCompiler(cfg, client=client)
    rs = ruleset(("R1", 1, True, TEXT_A))
    comp.prefetch(rs)
    await asyncio.sleep(1.5)                          # prefetch compile fails (429 burst, with retry pauses)
    h = comp.get_ruleset(rs)                          # the live handle, built at the RULES_UPDATE's turn
    await asyncio.sleep(0.4)                          # backoff over
    snap = await h.get(1.0)
    assert snap["complete"] is True, "live handle kept the prefetch failure after the backoff"


# ---- 5. backoff: no LLM storm --------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_backoff_prevents_storm(cfg):
    client = FakeClient({TEXT_A: [HTTPErr(500)]})
    comp = RuleCompiler(cfg, client=client)
    with pytest.raises(CompileError):
        await comp.compile_detailed(TEXT_A)
    after_first = client.n()
    for _ in range(50):
        snap = await comp.get_ruleset(ruleset(("R1", 1, True, TEXT_A))).get(0.5)
        assert snap["complete"] is False
        with pytest.raises(CompileError):
            await comp.compile_detailed(TEXT_A)
    assert client.n() == after_first


@pytest.mark.asyncio
async def test_calls_per_failed_text_under_persistent_429(cfg):
    """How many completions a single failing text costs (each SDK call may itself retry once: max_retries=1)."""
    client = FakeClient({TEXT_A: [HTTPErr(429)]})
    comp = RuleCompiler(cfg, client=client)
    with pytest.raises(CompileError):
        await comp.compile_detailed(TEXT_A)
    assert client.n() == 6     # 3 votes x 2 attempts, no delay between them (see CMP-02)


@pytest.mark.asyncio
async def test_backoff_expiry_retries_once(cfg, monkeypatch):
    monkeypatch.setenv("NW_COMPILE_FAIL_BACKOFF_S", "0.05")
    client = FakeClient({TEXT_A: [HTTPErr(500)] * 6 + [WIRE_A]})
    comp = RuleCompiler(cfg, client=client)
    with pytest.raises(CompileError):
        await comp.compile_detailed(TEXT_A)
    await asyncio.sleep(0.1)
    outs = await asyncio.gather(*(comp.compile_text(TEXT_A) for _ in range(10)))
    assert all(o == COMPILED_A for o in outs) and client.n() == 8


# ---- 6. cache keyed by text: ids, priorities, enabled ---------------------------------------------------------
@pytest.mark.asyncio
async def test_same_id_different_text_across_rulesets(cfg):
    client = FakeClient({TEXT_A: [WIRE_A], TEXT_B: [WIRE_B]})
    comp = RuleCompiler(cfg, client=client)
    s1 = await comp.get_ruleset(ruleset(("R1", 1, True, TEXT_A), version="v1")).get(1.0)
    s2 = await comp.get_ruleset(ruleset(("R1", 1, True, TEXT_B), version="v2")).get(1.0)
    assert s1["rules"][0]["when"]["fact"] == "event.amount"
    assert s2["rules"][0]["when"]["fact"] == "event.rail" and s2["rules"][0]["then"]["reason"] == "MULE_ACTIVITY"
    # a second compiler (another session) sharing nothing but the cache file
    comp2 = RuleCompiler(cfg, client=FakeClient())
    s3 = await comp2.get_ruleset(ruleset(("R1", 1, True, TEXT_B), version="v3")).get(1.0)
    assert s3["rules"][0]["when"]["fact"] == "event.rail"


@pytest.mark.asyncio
async def test_same_text_different_priority_and_ids(cfg):
    client = FakeClient({TEXT_A: [WIRE_A], TEXT_B: [WIRE_B]})
    comp = RuleCompiler(cfg, client=client)
    s1 = await comp.get_ruleset(ruleset(("RA", 5, True, TEXT_A), ("RB", 1, True, TEXT_B))).get(1.0)
    s2 = await comp.get_ruleset(ruleset(("RA", 0, True, TEXT_A), ("RB", 1, True, TEXT_B))).get(1.0)
    assert [r["id"] for r in s1["rules"]] == ["RB", "RA"]
    assert [r["id"] for r in s2["rules"]] == ["RA", "RB"]
    assert [r["priority"] for r in s2["rules"]] == [0, 1]
    # same text twice in one ruleset under two ids: both appear, one compile
    s3 = await comp.get_ruleset(ruleset(("X1", 3, True, TEXT_A), ("X2", 2, True, TEXT_A))).get(1.0)
    assert [r["id"] for r in s3["rules"]] == ["X2", "X1"]
    assert client.n(TEXT_A) == 2 and client.n(TEXT_B) == 2


@pytest.mark.asyncio
async def test_disabled_rules_are_never_compiled(cfg):
    client = FakeClient()      # any call raises AssertionError inside the compile
    comp = RuleCompiler(cfg, client=client)
    rs = {"version": "v", "default": {"decision": "APPROVE", "reason": "NONE"},
          "rules": [{"id": "D1", "priority": 1, "enabled": False, "text": TEXT_A},
                    {"id": "D2", "priority": 2, "enabled": "true", "text": TEXT_A + " x"},
                    {"id": "D3", "priority": 3, "text": TEXT_B}]}
    comp.prefetch(rs)
    snap = await comp.get_ruleset(rs).get(0.5)
    await asyncio.sleep(0.05)
    assert snap["rules"] == [] and snap["complete"] is True and client.calls == []


@pytest.mark.asyncio
async def test_same_text_enabled_in_one_ruleset_disabled_in_next(cfg):
    client = FakeClient({TEXT_A: [WIRE_A]})
    comp = RuleCompiler(cfg, client=client)
    on = await comp.get_ruleset(ruleset(("R1", 1, True, TEXT_A))).get(1.0)
    off = await comp.get_ruleset(ruleset(("R1", 1, False, TEXT_A))).get(1.0)
    assert len(on["rules"]) == 1 and off["rules"] == [] and off["complete"] is True


# ---- 7. fixtures first; JSONL only for clean results ----------------------------------------------------------
@pytest.mark.asyncio
async def test_fixtures_first_even_in_llm_mode_with_voting(cfg):
    client = FakeClient()
    comp = RuleCompiler(cfg, client=client)
    fx = FIXTURES[0]
    res = await comp.compile_detailed(fx["text"])
    assert res.source == "fixtures" and client.calls == []
    snap = await comp.get_ruleset(ruleset(("F1", 1, True, fx["text"]))).get(0.5)
    assert snap["complete"] is True and client.calls == [] and cache_lines(cfg) == []


@pytest.mark.asyncio
async def test_jsonl_written_once_for_clean_result(cfg):
    client = FakeClient({TEXT_A: [WIRE_A]})
    comp = RuleCompiler(cfg, client=client)
    await asyncio.gather(*(comp.compile_text(TEXT_A) for _ in range(5)))
    lines = cache_lines(cfg)
    assert len(lines) == 1 and json.loads(lines[0])["compiled"] == COMPILED_A


@pytest.mark.asyncio
async def test_bad_priority_type_does_not_wipe_whole_ruleset(cfg):
    """One rule with a null priority makes sort() raise TypeError; get() then returns NO rules at all. Upstream
    validation may prevent this input (recorded as CMP-05 only if reachable)."""
    client = FakeClient({TEXT_A: [WIRE_A], TEXT_B: [WIRE_B]})
    comp = RuleCompiler(cfg, client=client)
    snap = await comp.get_ruleset(ruleset(("RA", 1, True, TEXT_A), ("RB", None, True, TEXT_B))).get(1.0)
    assert any(r["id"] == "RA" for r in snap["rules"]), f"whole ruleset dropped: {snap}"
