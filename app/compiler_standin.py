"""Fixtures-only stand-in for the rule compiler (same interface as BRIEF_RULE_COMPILER.md §3.3).

Used until feat/rule-compiler is merged, and by tests. It knows only the rule texts in the
fixtures file (plus any registered with `register`).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger("nightwatch.compiler")


class CompileError(Exception):
    pass


class StandInCompiler:
    def __init__(self, fixtures_path: Path | None = None):
        self.known: dict[str, dict] = {}
        if fixtures_path is not None and Path(fixtures_path).exists():
            data = json.loads(Path(fixtures_path).read_text(encoding="utf-8"))
            for item in data.get("rules", []):
                self.known[item["text"]] = item["compiled"]

    def register(self, text: str, compiled: dict) -> None:
        self.known[text] = compiled

    async def compile_text(self, text: str) -> dict:
        if text not in self.known:
            raise CompileError("unknown rule text (stand-in compiler knows fixtures only)")
        return self.known[text]

    def prefetch(self, ruleset: dict) -> None:
        return None

    def get_ruleset(self, ruleset: dict) -> "_Handle":
        return _Handle(self, ruleset)


class _Handle:
    def __init__(self, compiler: StandInCompiler, ruleset: dict):
        self.compiler, self.ruleset = compiler, ruleset

    async def get(self, timeout_s: float) -> dict[str, Any]:
        rules, failed = [], []
        for r in self.ruleset.get("rules") or []:
            if not r.get("enabled", False):
                continue
            compiled = self.compiler.known.get(r.get("text"))
            if compiled is None:
                failed.append(r.get("id"))
                log.warning("stand-in compiler: no fixture for rule %s", r.get("id"))
                continue
            rules.append({"id": r["id"], "priority": r["priority"], **compiled})
        rules.sort(key=lambda x: (x["priority"], x["id"]))
        return {
            "version": str(self.ruleset.get("version", "")),
            "default": self.ruleset.get("default") or {"decision": "APPROVE", "reason": "NONE"},
            "rules": rules,
            "complete": not failed,
            "failed": failed,
        }
