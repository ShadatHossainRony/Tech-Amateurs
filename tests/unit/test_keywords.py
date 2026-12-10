import re
from pathlib import Path

from app.rules import keywords as kw

ROOT = Path(__file__).resolve().parents[2]


def _spec_section_8() -> str:
    text = (ROOT / "docs" / "SPEC.md").read_text(encoding="utf-8")
    start = text.index("## 8. Facts")
    end = text.index("## 9.", start)
    return text[start:end]


def _expand(token: str) -> list[str]:
    """Expand `a.{x, y}` and `f.x_{N}m` (with the N list given in the same table row)."""
    m = re.fullmatch(r"(.*)\{([^}]*)\}(.*)", token)
    if not m:
        return [token]
    head, inner, tail = m.groups()
    return [f"{head}{part.strip()}{tail}" for part in inner.split(",")]


def _spec_keywords() -> set[str]:
    sec = _spec_section_8()
    s81 = sec[sec.index("### 8.1"):sec.index("### 8.2")]
    rest = sec[sec.index("### 8.2"):sec.index("### 8.4")]
    found: set[str] = set()
    # 8.1: a paragraph listing `event.…` keywords (backtick spans may wrap across lines)
    keywords_par = s81[s81.index("Keywords:"):]
    for tok in re.findall(r"`([^`]+)`", keywords_par.replace("\n", " ")):
        found.update(_expand(re.sub(r"\s+", " ", tok)))
    # 8.2 / 8.3: tables whose first cell is the keyword
    for line in rest.splitlines():
        m = re.match(r"\|\s*`([^`]+)`(.*)", line)
        if not m:
            continue
        tok, tail = m.groups()
        if "{N}" in tok:
            n_values = re.search(r"N ∈ \{([^}]*)\}", tail)
            assert n_values, line
            found.update(tok.replace("{N}", n.strip()) for n in n_values.group(1).split(","))
        else:
            found.add(tok)
    return found


def test_counts():
    assert len(kw.EVENT_FIELDS) == 36
    assert len(kw.BUILTIN_FACTS) == 8
    assert len(kw.FEATURES) == 49
    assert len(kw.ALL_KEYWORDS) == 93


def test_kinds_are_disjoint_and_prefixed():
    assert not (set(kw.EVENT_FIELDS) & set(kw.BUILTIN_FACTS))
    assert not (set(kw.EVENT_FIELDS) & set(kw.FEATURES))
    assert all(k.startswith("event.") for k in kw.EVENT_FIELDS)
    assert all(k.startswith("f.") for k in kw.FEATURES)
    assert all(k.split(".")[0] in {"account", "txn", "counterparty"} for k in kw.BUILTIN_FACTS)


def test_every_spec_keyword_present():
    spec = _spec_keywords()
    assert len(spec) >= 93
    missing = spec - kw.ALL_KEYWORDS
    assert not missing, missing
    # and nothing invented: every table keyword is named in SPEC §8
    extra = kw.ALL_KEYWORDS - spec
    assert not extra, extra


def test_expanded_windows():
    for n in (20, 30, 45, 60):
        assert f"f.failed_logins_{n}m" in kw.FEATURES
    for n in (10, 15, 20, 25, 30):
        assert f"f.out_count_{n}m" in kw.FEATURES
    for n in (15, 30, 60, 90):
        assert f"f.out_sum_{n}m" in kw.FEATURES
    assert "f.failed_logins_35m" not in kw.ALL_KEYWORDS
    assert "f.out_sum_30m_inc" in kw.FEATURES


def test_meanings_non_empty_and_current_event_flag():
    for k, v in {**kw.EVENT_FIELDS, **kw.BUILTIN_FACTS, **kw.FEATURES}.items():
        assert v and v.strip(), k
    cur = {"f.agents_90m", "f.card_max_120m", "f.cp_senders_30m", "f.out_sum_30m_inc",
           "f.senders_15m", "f.senders_to_cp_60m"}
    for k in cur:
        assert "also counts" in kw.FEATURES[k], k
    assert "does not count" in kw.FEATURES["f.payers_60m"]
    assert "does not count" in kw.FEATURES["f.out_sum_30m"]


def test_constants():
    assert kw.DECISIONS == ("APPROVE", "HOLD", "DECLINE")
    assert kw.REASONS == ("ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
                          "CARD_TESTING", "DORMANT_REACTIVATION", "NONE")
    assert kw.OPERATORS == ("eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing")
    assert kw.UNDEFINED_PREFIX == "UNDEFINED:"
    assert isinstance(kw.ALL_KEYWORDS, frozenset)
