"""Test setup: offline compiler (fixtures only) and a fresh session manager per test."""

import os

os.environ["NW_COMPILER_MODE"] = "fixtures"

import httpx  # noqa: E402
import pytest  # noqa: E402

from app.compiler_standin import StandInCompiler  # noqa: E402
from app.config import settings  # noqa: E402
from app.main import app  # noqa: E402
from app.session import SessionManager  # noqa: E402


@pytest.fixture
def compiler() -> StandInCompiler:
    return StandInCompiler(settings.rule_fixtures)


@pytest.fixture
async def client(compiler):
    app.state.manager = SessionManager(compiler, budget_s=7.0, ttl_s=7200)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c
