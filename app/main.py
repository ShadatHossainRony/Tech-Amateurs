"""HTTP entry point: GET /health and POST /decide."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

from app.config import settings
from app.session import SessionManager, fingerprint
from app.timeutil import parse_ts
from app.validation import ApiError, validate

logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("nightwatch")


def make_compiler():
    """The real compiler once feat/rule-compiler is merged; the fixtures stand-in otherwise."""
    if settings.compiler_mode != "fixtures":
        try:
            from app.rules.compiler import RuleCompiler  # provided by feat/rule-compiler
        except ModuleNotFoundError as exc:
            if exc.name != "app.rules.compiler":
                raise
            log.warning("app.rules.compiler not available; using the fixtures stand-in compiler")
        else:
            return RuleCompiler(settings=settings)
    from app.compiler_standin import StandInCompiler
    return StandInCompiler(settings.rule_fixtures)


async def _evict_loop(app: FastAPI) -> None:
    while True:
        await asyncio.sleep(300)
        removed = app.state.manager.evict_idle()
        if removed:
            log.info("evicted %d idle sessions", removed)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    task = asyncio.create_task(_evict_loop(app))
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.state.manager = SessionManager(make_compiler(), settings.request_budget_s, settings.session_ttl_s,
                                   settings.gap_grace_s, settings.gap_quiet_s, settings.gap_max_s)


_WELCOME_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Night Watch · Tech-Amateurs</title>
<style>
  body{margin:0;font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:#1e1033;color:#f5f3ff}
  main{max-width:760px;margin:0 auto;padding:56px 24px}
  .tag{display:inline-block;background:#ec4899;color:#fff;font-weight:700;letter-spacing:.08em;font-size:12px;
       padding:4px 10px;border-radius:999px}
  h1{font-size:44px;margin:16px 0 4px}
  h2{font-size:18px;font-weight:600;color:#fbcfe8;margin:0 0 28px}
  p{line-height:1.6;color:#e9e5ff}
  .card{background:#2e1a4d;border:1px solid #4c2f78;border-radius:12px;padding:18px 22px;margin:22px 0}
  code{background:#140a24;color:#fde68a;padding:2px 6px;border-radius:6px}
  ul{padding-left:20px;line-height:1.8}
  .muted{color:#c4b5fd;font-size:14px}
  a{color:#f9a8d4}
</style></head>
<body><main>
  <span class="tag">BYTE CITY AI HACKATHON · RUET CSE FEST 2K27</span>
  <h1>Night Watch</h1>
  <h2>Welcome to Team Tech-Amateurs' solution for Mission 01 (online preliminary)</h2>
  <p>A real-time fraud rule engine for Byte City Bank. It compiles the risk desk's plain-English fraud rules into
     exact rules, keeps every balance, hold and freeze exact, and stays correct when events arrive late, twice
     or out of order.</p>
  <div class="card">
    <strong>Service status:</strong> running.
    <ul>
      <li><code>GET /health</code>: readiness check</li>
      <li><code>POST /decide</code>: one event in, one decision out</li>
    </ul>
  </div>
  <div class="card muted">
    Organized by the Department of CSE, RUET.<br>
    Presented by <strong>Pubali Bank PLC</strong> · Technical partners <strong>Poridhi.io</strong> and
    <strong>GOTMYHOST</strong> · Silver sponsor <strong>Dynamic Solution Innovators Ltd.</strong> ·
    Club partner <strong>RUET Computing Society</strong>.
  </div>
  <p class="muted">Source: <a href="https://github.com/ShadatHossainRony/Tech-Amateurs">github.com/ShadatHossainRony/Tech-Amateurs</a></p>
</main></body></html>
"""


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def welcome() -> HTMLResponse:
    """Landing page for people opening the base URL in a browser. The grader only uses /health and /decide."""
    return HTMLResponse(_WELCOME_HTML)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    started = time.perf_counter()
    body = await request.body()
    manager: SessionManager = request.app.state.manager
    try:
        ev = validate(body, manager.sessions)
    except ApiError as err:
        log.info("400 %s", err.code)
        return JSONResponse(status_code=err.status, content={"error": err.code}, headers=_timing(started))

    fp = fingerprint(ev)
    ev["_t"] = parse_ts(ev["ts"])
    stored = await manager.handle(ev, fp)
    log.info("%s seq=%s %s -> %s %s %.0fms", ev["session_id"], ev["seq"], ev["type"], stored.status,
             stored.body.get("decision") or stored.body.get("error"), (time.perf_counter() - started) * 1000)
    return JSONResponse(status_code=stored.status, content=stored.body, headers=_timing(started))


def _timing(started: float) -> dict[str, str]:
    """Server-side time (incl. waiting for order / rules) for remote diagnosis; ignored by the grader."""
    return {"Server-Timing": f"app;dur={(time.perf_counter() - started) * 1000:.1f}"}
