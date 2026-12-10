"""Replay every synthetic night in tests/nights/ (expected answers derived by hand from the spec)."""

import json
from pathlib import Path

import pytest

from tests.replay.replay import replay

NIGHTS_DIR = Path(__file__).resolve().parents[1] / "nights"
NIGHTS = sorted(p for p in NIGHTS_DIR.glob("*.json") if not p.name.endswith(".rules.json"))


@pytest.mark.parametrize("path", NIGHTS, ids=[p.stem for p in NIGHTS])
async def test_synthetic_night(path, client, compiler):
    rules_file = path.with_name(path.stem + ".rules.json")
    if rules_file.exists():
        for item in json.loads(rules_file.read_text(encoding="utf-8"))["rules"]:
            compiler.register(item["text"], item["compiled"])
    night = json.loads(path.read_text(encoding="utf-8"))
    report = await replay(night, client)
    assert report.failed == 0, report.render()
