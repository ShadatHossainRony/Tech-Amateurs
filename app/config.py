"""Runtime settings, read once from the environment (and from a local .env file if present)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _env(name: str, default: str) -> str:
    value = os.environ.get(name, "").strip()
    return value if value else default


@dataclass(frozen=True)
class Settings:
    openai_api_key: str | None
    model: str
    reasoning_effort: str
    temperature: float
    compiler_mode: str          # "llm" | "fixtures"
    rule_fixtures: Path
    cache_path: Path
    compile_timeout_s: float
    request_budget_s: float
    gap_grace_s: float          # safety margin on top of config.gap_timeout_ms (design decision D7)
    gap_quiet_s: float          # extend the gap wait while the night still receives events…
    gap_max_s: float            # …up to this total (from the first waiting arrival)
    reason_policy: str          # "all_matched" | "final_decision_only"
    session_ttl_s: float
    log_level: str


def load_settings() -> Settings:
    return Settings(
        openai_api_key=os.environ.get("OPENAI_API_KEY") or None,
        model=_env("NW_MODEL", ""),
        reasoning_effort=_env("NW_REASONING_EFFORT", "low"),
        temperature=float(_env("NW_TEMPERATURE", "0")),
        compiler_mode=_env("NW_COMPILER_MODE", "llm"),
        rule_fixtures=PROJECT_ROOT / _env("NW_RULE_FIXTURES", "tests/fixtures/compiled_rules.json"),
        cache_path=PROJECT_ROOT / _env("NW_CACHE_PATH", "data/compile_cache.jsonl"),
        compile_timeout_s=float(_env("NW_COMPILE_TIMEOUT_S", "6.0")),
        request_budget_s=float(_env("NW_REQUEST_BUDGET_S", "6.0")),
        gap_grace_s=float(_env("NW_GAP_GRACE_MS", "500")) / 1000.0,
        gap_quiet_s=float(_env("NW_GAP_QUIET_MS", "1000")) / 1000.0,
        gap_max_s=float(_env("NW_GAP_MAX_MS", "4000")) / 1000.0,
        reason_policy=_env("NW_REASON_POLICY", "all_matched"),
        session_ttl_s=float(_env("NW_SESSION_TTL_S", "7200")),
        log_level=_env("LOG_LEVEL", "INFO").upper(),
    )


settings = load_settings()
