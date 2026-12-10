"""End-to-end: the organizers' Night 0 must match field for field (PLAN checkpoint A)."""

import json
from pathlib import Path

from tests.replay.replay import replay

NIGHT_0 = Path(__file__).resolve().parents[1] / "fixtures" / "night_0.json"


async def test_night0_matches_expected(client):
    night = json.loads(NIGHT_0.read_text(encoding="utf-8"))
    report = await replay(night, client)
    assert report.failed == 0, report.render()
    assert report.checks > 20


async def test_night0_twice_is_idempotent(client):
    """Re-sending every delivery of a finished night returns the same responses."""
    night = json.loads(NIGHT_0.read_text(encoding="utf-8"))
    first = await replay(night, client, fresh_sessions=False)
    second = await replay(night, client, fresh_sessions=False)
    assert first.failed == 0 and second.failed == 0, second.render()
