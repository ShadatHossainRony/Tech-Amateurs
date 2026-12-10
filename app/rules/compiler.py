"""Rule compiler: English rule text -> compiled rule dict (BRIEF §3.3).

Lookup order for a text (exact text, no normalization):
  1. in-memory cache   2. fixtures file   3. JSONL cache   4. the LLM (only when compiler_mode == "llm")

Everything runs on the web server's single asyncio loop: no blocking calls.

Extra knobs (read from the environment here, see docs/COMPILER.md):
  NW_COMPILE_ATTEMPTS      LLM attempts per text, including the guard retry (default 2)
  NW_COMPILE_VOTES         independent compiles per new text, compared by meaning (default 2; a third
                           breaks a disagreement; 1 disables voting)
  NW_COMPILE_FAIL_BACKOFF_S  seconds before a failed text is retried by a later money event (default 3)
  NW_COMPILE_RETRY_PAUSE_S   random pause (up to this) before retrying after an API/network error (default 0.4)
  NW_SEED                  seed sent to non-reasoning models (default 7)
  NW_MODEL_KIND            "reasoning" | "chat" | "auto" (default auto: guessed from the model name)
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import os
import random
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openai  # noqa: F401  warm import at startup: a lazy import stalled the event loop on the first compile (DL-09)

from app.config import settings as default_settings
from app.rules import guards, schema
from app.rules.prompt import SYSTEM_PROMPT, user_message

log = logging.getLogger("nightwatch.compiler")


class CompileError(Exception):
    """A rule text could not be compiled."""


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


_REASONING_NAME = re.compile(r"^(o\d|gpt-5|gpt-6|gpt-oss)", re.I)


@dataclass
class CompileResult:
    compiled: dict
    source: str                      # "memory" | "fixtures" | "cache" | "llm"
    ms: float = 0.0
    attempts: int = 0
    problems: list[str] = field(default_factory=list)   # guard problems left on the chosen candidate
    notes: list[str] = field(default_factory=list)      # outcome corrections
    votes: str = ""                                       # e.g. "2/2" (voting)
    confident: bool = True                                # False: no majority / single vote -> never persisted


class RuleCompiler:
    def __init__(self, settings=default_settings, client=None, *, model: str | None = None,
                 use_stores: bool = True):
        """client: injectable fake for tests (default AsyncOpenAI, created lazily).
        model: overrides settings.model (spike / eval). use_stores=False skips fixtures and the JSONL cache
        (fresh compiles for the eval)."""
        self.settings = settings
        self._client = client
        self.model = model or settings.model
        self.use_stores = use_stores
        self.attempts = max(1, _env_int("NW_COMPILE_ATTEMPTS", 2))
        self.votes = max(1, _env_int("NW_COMPILE_VOTES", 2))
        self.fail_backoff_s = _env_float("NW_COMPILE_FAIL_BACKOFF_S", 3.0)
        self.retry_pause_s = _env_float("NW_COMPILE_RETRY_PAUSE_S", 0.4)
        self.seed = _env_int("NW_SEED", 7)
        self.model_kind = os.environ.get("NW_MODEL_KIND", "auto").strip().lower() or "auto"
        self._mem: dict[str, dict] = {}
        self._fixtures: dict[str, dict] = {}
        self._cache: dict[str, dict] = {}
        self._inflight: dict[str, asyncio.Task] = {}
        self._failed_at: dict[str, float] = {}
        self._dropped_params: set[str] = set()
        self._json_mode = False          # set if strict structured outputs are rejected
        if use_stores:
            self._fixtures = self._load_fixtures(Path(settings.rule_fixtures))
            self._cache = self._load_cache(Path(settings.cache_path))

    # -----------------------------------------------------------------------------------------------------------
    # stores
    # -----------------------------------------------------------------------------------------------------------
    @staticmethod
    def _load_fixtures(path: Path) -> dict[str, dict]:
        out: dict[str, dict] = {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return out
        except Exception:  # noqa: BLE001
            log.exception("cannot read rule fixtures %s", path)
            return out
        for item in data.get("rules", []) if isinstance(data, dict) else []:
            text, compiled = item.get("text"), item.get("compiled")
            if isinstance(text, str) and not schema.validate(compiled):
                out[text] = compiled
            else:
                log.warning("skipping invalid fixture %r", item.get("source"))
        return out

    @staticmethod
    def _load_cache(path: Path) -> dict[str, dict]:
        out: dict[str, dict] = {}
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return out
        except Exception:  # noqa: BLE001
            log.exception("cannot read compile cache %s", path)
            return out
        for line in lines:
            try:
                rec = json.loads(line)
                if isinstance(rec.get("text"), str) and not schema.validate(rec.get("compiled")):
                    out[rec["text"]] = rec["compiled"]
            except Exception:  # noqa: BLE001  (a torn last line must not break startup)
                continue
        return out

    def _persist(self, text: str, compiled: dict) -> None:
        path = Path(self.settings.cache_path)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            rec = {"text": text, "compiled": compiled, "model": self.model, "ts": int(time.time())}
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:  # noqa: BLE001
            log.exception("cannot append to compile cache %s", path)

    # -----------------------------------------------------------------------------------------------------------
    # public API
    # -----------------------------------------------------------------------------------------------------------
    async def compile_text(self, text: str) -> dict:
        res = await self.compile_detailed(text)
        return copy.deepcopy(res.compiled)

    async def compile_detailed(self, text: str) -> CompileResult:
        if text in self._mem:
            return CompileResult(self._mem[text], "memory")
        task = self._task_for(text)
        try:
            return await asyncio.shield(task)
        except CompileError:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            raise CompileError(f"{type(e).__name__}: {e}") from e

    def prefetch(self, ruleset: dict) -> None:
        try:
            self.get_ruleset(ruleset)
        except Exception:  # noqa: BLE001
            log.exception("prefetch failed")

    def get_ruleset(self, ruleset: dict) -> "RulesetHandle":
        return RulesetHandle(self, ruleset)

    # -----------------------------------------------------------------------------------------------------------
    # tasks and in-flight dedup
    # -----------------------------------------------------------------------------------------------------------
    def _task_for(self, text: str, respect_backoff: bool = True) -> asyncio.Future:
        """A future for this text's compile, shared by every caller. Never raises (needs a running loop).
        respect_backoff=False (a new ruleset handle) retries a recently failed text at once (CMP-01)."""
        loop = asyncio.get_running_loop()
        if text in self._mem:
            fut = loop.create_future()
            fut.set_result(CompileResult(self._mem[text], "memory"))
            return fut
        task = self._inflight.get(text)
        if task is not None:
            return task
        failed = self._failed_at.get(text)
        if respect_backoff and failed is not None and time.monotonic() - failed < self.fail_backoff_s:
            fut = loop.create_future()
            fut.set_exception(CompileError("compile failed recently; backing off"))
            fut.exception()  # mark retrieved
            return fut
        task = loop.create_task(self._compile(text), name=f"compile-{text_hash(text)}")
        self._inflight[text] = task

        def _done(t: asyncio.Task) -> None:
            self._inflight.pop(text, None)
            if t.cancelled():
                return
            if t.exception() is not None:
                self._failed_at[text] = time.monotonic()

        task.add_done_callback(_done)
        return task

    async def _compile(self, text: str) -> CompileResult:
        if self.use_stores:
            for source, store in (("fixtures", self._fixtures), ("cache", self._cache)):
                if text in store:
                    self._mem[text] = store[text]
                    return CompileResult(store[text], source)
        if self.settings.compiler_mode != "llm":
            raise CompileError(f"text not in fixtures ({self.settings.compiler_mode} mode): {text_hash(text)}")
        res = await self._compile_llm(text)
        self._mem[text] = res.compiled
        self._failed_at.pop(text, None)
        if self.use_stores and not res.problems and res.confident:
            self._persist(text, res.compiled)
        return res

    # -----------------------------------------------------------------------------------------------------------
    # LLM path
    # -----------------------------------------------------------------------------------------------------------
    def _get_client(self):
        if self._client is None:
            if not self.settings.openai_api_key:
                raise CompileError("OPENAI_API_KEY is not set")
            from openai import AsyncOpenAI

            self._client = AsyncOpenAI(api_key=self.settings.openai_api_key, max_retries=1,
                                       timeout=self.settings.compile_timeout_s)
        return self._client

    def _is_reasoning(self) -> bool:
        if self.model_kind in ("reasoning", "chat"):
            return self.model_kind == "reasoning"
        return bool(_REASONING_NAME.match(self.model or ""))

    def _params(self, text: str, complaint: str | None) -> dict:
        p: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": user_message(text, complaint)}],
            "response_format": {"type": "json_object"} if self._json_mode else schema.RESPONSE_FORMAT,
            "timeout": self.settings.compile_timeout_s,
        }
        if self._is_reasoning():
            p["reasoning_effort"] = self.settings.reasoning_effort
        else:
            p["temperature"] = self.settings.temperature
            p["seed"] = self.seed
        for k in self._dropped_params:
            p.pop(k, None)
        return p

    async def _call(self, text: str, complaint: str | None) -> str:
        """One completion; adapts once per rejected parameter. Returns the message content."""
        client = self._get_client()
        for _ in range(4):
            try:
                resp = await client.chat.completions.create(**self._params(text, complaint))
            except Exception as e:  # noqa: BLE001
                msg = str(e).lower()
                if getattr(e, "status_code", None) == 400:
                    for param in ("temperature", "seed", "reasoning_effort"):
                        if param in msg and param not in self._dropped_params:
                            log.warning("model %s rejected %s; dropping it", self.model, param)
                            self._dropped_params.add(param)
                            break
                    else:
                        if not self._json_mode and ("response_format" in msg or "schema" in msg):
                            log.warning("strict schema rejected (%s); falling back to JSON mode", e)
                            self._json_mode = True
                        else:
                            raise
                    continue
                raise
            choice = resp.choices[0]
            if getattr(choice.message, "refusal", None):
                raise schema.SchemaError(f"refusal: {choice.message.refusal}")
            if choice.finish_reason == "length":
                raise schema.SchemaError("output truncated")
            return choice.message.content or ""
        raise CompileError("too many parameter adaptations")

    async def _compile_llm(self, text: str) -> CompileResult:
        """Voting: two independent compiles in parallel; if their meanings agree, done. Otherwise (or if one
        failed) a third compile, and the majority meaning wins. A random mistranslation now has to happen
        twice, the same way, to get through."""
        if self.votes <= 1:
            return await self._compile_llm_once(text)
        h = text_hash(text)
        t0 = time.monotonic()
        first = await asyncio.gather(*(self._compile_llm_once(text) for _ in range(2)), return_exceptions=True)
        ok = [r for r in first if isinstance(r, CompileResult)]
        errors = [r for r in first if isinstance(r, BaseException)]
        if len(ok) == 2 and vote_key(ok[0].compiled) == vote_key(ok[1].compiled):
            chosen, agree, total = min(ok, key=lambda r: len(r.problems)), 2, 2
        else:
            log.warning("compile %s: first two votes %s; asking a third", h,
                        "disagree" if len(ok) == 2 else f"have {len(errors)} failure(s)")
            third = await asyncio.gather(self._compile_llm_once(text), return_exceptions=True)
            ok += [r for r in third if isinstance(r, CompileResult)]
            errors += [r for r in third if isinstance(r, BaseException)]
            if not ok:
                raise CompileError("; ".join(str(e) for e in errors) or "no vote succeeded")
            groups: dict[str, list[CompileResult]] = {}
            for r in ok:
                groups.setdefault(vote_key(r.compiled), []).append(r)
            # biggest group first; among equal sizes, the one whose best member has fewest guard problems
            best_group = max(groups.values(), key=lambda g: (len(g), -min(len(r.problems) for r in g)))
            chosen = min(best_group, key=lambda r: len(r.problems))
            agree, total = len(best_group), len(ok)
            if agree < 2:
                log.error("compile %s: no majority among %d votes; kept the candidate with fewest guard problems",
                          h, total)
        ms = (time.monotonic() - t0) * 1000
        log.info("compile %s voted %d/%d in %.0f ms", h, agree, total, ms)
        return CompileResult(chosen.compiled, "llm", ms, chosen.attempts, chosen.problems, chosen.notes,
                             votes=f"{agree}/{total}", confident=agree >= 2)

    async def _compile_llm_once(self, text: str) -> CompileResult:
        h = text_hash(text)
        t0 = time.monotonic()
        best: guards.GuardResult | None = None
        complaint: str | None = None
        errors: list[str] = []
        n = 0
        for n in range(1, self.attempts + 1):
            a0 = time.monotonic()
            try:
                raw = await self._call(text, complaint)
                candidate = schema.parse_llm_text(raw)
                res = guards.check(text, candidate)
            except (schema.SchemaError, CompileError) as e:
                errors.append(str(e))
                complaint = f"your output was invalid ({e})"
                log.warning("compile %s attempt %d failed in %.0f ms: %s", h, n, (time.monotonic() - a0) * 1000, e)
                continue
            except Exception as e:  # noqa: BLE001  (network, timeout, API errors)
                errors.append(f"{type(e).__name__}: {e}")
                log.warning("compile %s attempt %d error in %.0f ms: %s", h, n, (time.monotonic() - a0) * 1000,
                            errors[-1])
                if n < self.attempts and self.retry_pause_s > 0:   # CMP-02: don't hammer a struggling API
                    await asyncio.sleep(random.uniform(self.retry_pause_s / 2, self.retry_pause_s))
                continue
            log.info("compile %s attempt %d in %.0f ms; problems=%s notes=%s", h, n,
                     (time.monotonic() - a0) * 1000, res.problems, res.notes)
            if best is None or len(res.problems) < len(best.problems):
                best = res
            if not res.problems:
                break
            complaint = "; ".join(res.problems)
        ms = (time.monotonic() - t0) * 1000
        if best is None:
            log.error("compile %s FAILED after %d attempts in %.0f ms: %s", h, n, ms, errors)
            raise CompileError("; ".join(errors) or "no attempt succeeded")
        if best.problems:
            log.error("compile %s kept a candidate with guard problems: %s", h, best.problems)
        return CompileResult(best.compiled, "llm", ms, n, best.problems, best.notes)


def _prio(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def vote_key(compiled: dict) -> str:
    """Canonical MEANING of a compiled rule, for voting. Forms that always evaluate identically get the same
    key: a one-child all/any and its child; nested groups of the same kind (flattened); child and list order;
    `in [x]` and `eq x`; an any-group of eq leaves on one fact and `in` with those values; not(not(x)) and x;
    any note after "UNDEFINED:". Anything else that differs is a real disagreement."""
    def leaf(fact: str, op: str, value: Any) -> tuple:
        if isinstance(fact, str) and fact.startswith("UNDEFINED:"):
            fact = "UNDEFINED:"
        if op == "in" and isinstance(value, list) and len(value) == 1:
            op, value = "eq", value[0]
        if op in ("in", "not_in", "contains_any") and isinstance(value, list):
            value = sorted({json.dumps(v, sort_keys=True) for v in value})
        else:
            value = json.dumps(value, sort_keys=True)
        return ("leaf", fact, op, value)

    def norm(node: Any) -> tuple:
        if not isinstance(node, dict):
            return ("bad", json.dumps(node, sort_keys=True, default=str))
        for kind in ("all", "any"):
            if kind in node:
                kids = []
                for child in node[kind] if isinstance(node[kind], list) else []:
                    c = norm(child)
                    kids.extend(c[1] if c[0] == kind else [c])        # flatten same-kind nesting
                if len(kids) == 1:
                    return kids[0]
                if kind == "any" and len(kids) > 1 and all(k[0] == "leaf" and k[2] == "eq" for k in kids) \
                        and len({k[1] for k in kids}) == 1:            # eq a OR eq b  ==  in [a, b]
                    return ("leaf", kids[0][1], "in", sorted({k[3] for k in kids}))
                return (kind, sorted(kids, key=lambda k: json.dumps(k)))
        if "not" in node:
            inner = norm(node["not"])
            return inner[1] if inner[0] == "not" else ("not", inner)
        return leaf(node.get("fact"), node.get("op"), node.get("value"))

    then = compiled.get("then") or {}
    decision = then.get("decision")
    key = {"when": norm(compiled.get("when")), "decision": decision, "reason": then.get("reason"),
           "freeze": bool(then.get("freeze")) and decision == "DECLINE", "stop": bool(compiled.get("stop"))}
    return json.dumps(key, sort_keys=True, ensure_ascii=False)


class RulesetHandle:
    def __init__(self, compiler: RuleCompiler, ruleset: dict):
        self._compiler = compiler
        self._version = ""
        self._default = {"decision": "APPROVE", "reason": "NONE"}
        self._rules: list[dict] = []
        self._futures: dict[str, asyncio.Future] = {}
        try:
            self._version = str(ruleset.get("version", ""))
            d = ruleset.get("default") or {}
            self._default = {"decision": d.get("decision", "APPROVE"), "reason": d.get("reason", "NONE")}
            for r in ruleset.get("rules") or []:
                if r.get("enabled") is not True:
                    continue
                self._rules.append(r)
                text = r.get("text")
                if isinstance(text, str) and text not in self._futures:
                    self._futures[text] = compiler._task_for(text)
        except Exception:  # noqa: BLE001
            log.exception("bad ruleset passed to get_ruleset")

    async def get(self, timeout_s: float) -> dict:
        try:
            # CMP-01: a compile that failed (429, 5xx, timeout) is retried by later money events, throttled by the
            # backoff, instead of disabling the rule for the rest of the ruleset.
            for text, fut in list(self._futures.items()):
                if fut.done() and (fut.cancelled() or fut.exception() is not None):
                    self._futures[text] = self._compiler._task_for(text)
            pending = [f for f in self._futures.values() if not f.done()]
            if pending and timeout_s > 0:
                await asyncio.wait(pending, timeout=timeout_s)
            return self._snapshot()
        except Exception:  # noqa: BLE001
            log.exception("RulesetHandle.get failed")
            return {"version": self._version, "default": dict(self._default), "rules": [],
                    "complete": False, "failed": [str(r.get("id")) for r in self._rules]}

    def _snapshot(self) -> dict:
        rules: list[dict] = []
        failed: list[str] = []
        for r in self._rules:
            fut = self._futures.get(r.get("text"))
            ok = fut is not None and fut.done() and not fut.cancelled() and fut.exception() is None
            if not ok:
                failed.append(r.get("id"))
                continue
            c = copy.deepcopy(fut.result().compiled)
            rules.append({"id": r.get("id"), "priority": r.get("priority"), "when": c["when"], "then": c["then"],
                          "stop": c["stop"]})
        rules.sort(key=lambda x: (_prio(x.get("priority")), str(x.get("id"))))
        if failed:
            log.warning("ruleset %s incomplete: %s not compiled", self._version, failed)
        return {"version": self._version, "default": dict(self._default), "rules": rules,
                "complete": not failed, "failed": failed}
