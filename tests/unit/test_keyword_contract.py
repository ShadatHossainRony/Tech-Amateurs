"""The core engine and the rule compiler must agree on the keyword table (BRIEF §3.1)."""

from app.facts import KNOWN_KEYWORDS
from app.rules import keywords


def test_engine_and_compiler_share_the_same_93_keywords():
    assert KNOWN_KEYWORDS == set(keywords.ALL_KEYWORDS)
    assert len(keywords.ALL_KEYWORDS) == 93
