"""Features and built-in facts (RL §1.6, §2; SPEC §8)."""

from app.facts import KNOWN_KEYWORDS, FactContext, resolve
from app.features import FEATURES
from app.rules.engine import MISSING
from tests.unit.helpers import beneficiary_add, card, cashout, customer, hist, login, sim_swap, transfer


def fact(name, current, history, balance=0, fraud=()):
    hist(current)
    return resolve(name, current, FactContext(history, balance, set(fraud)))


def test_keyword_counts():
    assert len(FEATURES) == 49
    assert len(KNOWN_KEYWORDS) == 93


def test_window_includes_both_ends():
    h = hist(login("S", 2, 0), login("S", 3, 1), login("S", 4, 2, success=True))
    cur = transfer("S", 5, 45, 100)                     # exactly 45 min after the first login
    assert fact("f.failed_logins_45m", cur, h) == 2
    assert fact("f.failed_logins_45m", transfer("S", 5, 46, 100), h) == 1
    assert fact("f.failed_25m", cur, h) == 0


def test_current_event_counts_only_for_inc_features():
    h = hist(transfer("S", 2, 0, 1000, payee="X-1", account="A-1"))
    cur = transfer("S", 3, 5, 500, payee="X-1", account="A-1")
    assert fact("f.out_count_10m", cur, h) == 1
    assert fact("f.out_sum_15m", cur, h) == 1000
    assert fact("f.out_sum_30m_inc", cur, h) == 1500
    other = transfer("S", 3, 5, 500, payee="X-1", account="A-2", cust=customer("C-2"))
    assert fact("f.payers_60m", other, h) == 1            # current not counted
    assert fact("f.senders_to_cp_60m", other, h) == 2     # current counted
    assert fact("f.senders_15m", other, h) == 2
    assert fact("f.cp_senders_30m", other, h) == 2


def test_missing_key_on_current_event_means_missing():
    h = hist(transfer("S", 2, 0, 20000, device="D-1"))
    assert fact("f.dev_big_60m", card("S", 3, 1, 10), h) is MISSING          # CARD_TXN has no device_id
    assert fact("f.card_30m", transfer("S", 3, 1, 10), h) is MISSING
    assert fact("counterparty.is_new", card("S", 3, 1, 10), h) is MISSING


def test_dev_big_ignores_cashouts_and_small_amounts():
    h = hist(transfer("S", 2, 0, 20000, device="D-1"), transfer("S", 3, 1, 9999, device="D-1"),
             cashout("S", 4, 2, 50000), transfer("S", 5, 3, 10000, device="D-2"))
    assert fact("f.dev_big_60m", transfer("S", 6, 4, 1, device="D-1"), h) == 1


def test_latest_memo_and_mins_since():
    h = hist(transfer("S", 2, 0, 1, memo="first"), transfer("S", 3, 1, 1))     # latest has no memo
    assert fact("f.last_memo", transfer("S", 4, 2, 1), h) is MISSING
    h2 = hist(transfer("S", 2, 0, 1, memo=""))
    assert fact("f.last_memo", transfer("S", 3, 2, 1), h2) == ""
    swap = hist(sim_swap("S", 2, 10))
    assert fact("f.mins_since_sim_swap", transfer("S", 3, 25 + 59 / 60, 1), swap) == 15    # rounded down
    assert fact("f.mins_since_sim_swap", transfer("S", 3, 30, 1), []) is MISSING


def test_distinct_max_and_empty_values():
    h = hist(cashout("S", 2, 0, 100, agent="AG-1"), cashout("S", 3, 1, 300, agent="AG-1"))
    cur = cashout("S", 4, 2, 50, agent="AG-2")
    assert fact("f.agents_90m", cur, h) == 2                # current counts
    assert fact("f.cash_max_45m", cur, h) == 300
    assert fact("f.cashouts_10m", cur, h) == 2
    assert fact("f.tr_max_60m", transfer("S", 5, 3, 1), h) is MISSING
    assert fact("f.card_max_120m", card("S", 5, 3, 77), []) == 77          # current counts
    assert fact("f.card_max_30m", card("S", 5, 3, 77), []) is MISSING


def test_out_new_sum_only_new_payees():
    h = hist(transfer("S", 2, 0, 100), transfer("S", 3, 1, 200, first_seen="2026-01-01"))
    assert fact("f.out_new_sum_90m", transfer("S", 4, 2, 1), h) == 100


def test_builtin_facts():
    cur = transfer("S", 3, 30, 15000, first_seen="2026-12-01", payee="X-7", geo="Rajshahi")
    assert fact("counterparty.first_seen_days", cur, []) == 9
    assert fact("counterparty.is_new", cur, []) is False
    assert fact("txn.geo_is_home", cur, []) is True
    assert fact("txn.amount_pct_of_monthly_avg", cur, []) == 50
    assert fact("txn.hour", cur, []) == 23
    assert fact("account.balance", cur, [], balance=1234) == 1234
    assert fact("counterparty.confirmed_fraud", cur, [], fraud={"X-7"}) is True
    zero_avg = transfer("S", 3, 30, 15000, cust=customer(avg=0))
    assert fact("txn.amount_pct_of_monthly_avg", zero_avg, []) == 1500000
    assert fact("txn.geo_is_home", card("S", 3, 30, 5), []) is MISSING


def test_mins_since_beneficiary_add_uses_latest_add_of_this_payee():
    h = hist(beneficiary_add("S", 2, 0, "X-7"), beneficiary_add("S", 3, 10, "X-7"), beneficiary_add("S", 4, 12, "X-8"))
    assert fact("counterparty.mins_since_beneficiary_add", transfer("S", 5, 20, 1, payee="X-7"), h) == 10
    assert fact("counterparty.mins_since_beneficiary_add", transfer("S", 5, 20, 1, payee="X-9"), h) is MISSING


def test_undefined_names_are_missing():
    assert fact("f.failed_logins_35m", transfer("S", 2, 1, 1), []) is MISSING
    assert fact("UNDEFINED:risk score", transfer("S", 2, 1, 1), []) is MISSING
