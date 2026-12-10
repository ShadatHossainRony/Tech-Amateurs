"""HTTP entry point: GET /health and POST /decide."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import settings

logging.basicConfig(
    level=settings.log_level,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("nightwatch")

app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    # Placeholder until validation, sessions and the pipeline are wired in (PLAN steps 5–7).
    await request.body()
    return JSONResponse(status_code=503, content={"error": "NOT_READY"})
