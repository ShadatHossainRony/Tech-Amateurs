"""The official keyword table of the Night Watch rule language (Rule Language §2).

Pure data. Meanings are copied from the organizer PDF so the compiler prompt can show them verbatim.
Interface contract shared with the engine (see tests/unit/test_keyword_contract.py). Do not rename anything here.
"""

from __future__ import annotations

_WIN = "whose time is in the {w} minutes before this event (both ends of the window included)"
_NOCUR = "The current event does not count."
_CUR = "The current event also counts if it qualifies."
_OUT4 = "transfers, MFS cash-outs, card payments or bill payments (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY)"


def _w(w: int) -> str:
    return _WIN.format(w=w)


# ---------------------------------------------------------------------------------------------------------------
# Event fields (36): read from the current event. A field the event does not have is missing.
# ---------------------------------------------------------------------------------------------------------------
EVENT_FIELDS: dict[str, str] = {
    "event.type": "The event type, one of the event types (LOGIN, DEVICE_CHANGE, SIM_SWAP, PASSWORD_RESET, "
                  "BENEFICIARY_ADD, TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY, SALARY_CREDIT, REMITTANCE_IN, "
                  "ANALYST_VERDICT).",
    "event.amount": "The amount in whole Taka (money events).",
    "event.account_id": "The customer's own account at the bank (money events).",
    "event.customer.id": "The customer.",
    "event.customer.segment": "The customer's segment: STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY or GENERAL.",
    "event.customer.age_band": "The customer's age band: 18-25, 26-35, 36-45, 46-59 or 60+.",
    "event.customer.account_age_days": "Days since the customer's account was opened.",
    "event.customer.last_active_days": "Days since the customer was last active before tonight.",
    "event.customer.avg_monthly_out": "The customer's average monthly outgoing amount in Taka.",
    "event.customer.home_geo": "The customer's usual city or district.",
    "event.geo": "Where this event was made (transfer, MFS cash-out, login).",
    "event.device_id": "The device used (transfer, login, password reset).",
    "event.rail": "The transfer rail: NPSB, BEFTN, RTGS or INTERNAL.",
    "event.memo": "Free text the customer wrote on a transfer or MFS cash-out; may be absent or null.",
    "event.counterparty.account_id": "The payee's account (transfer).",
    "event.counterparty.bank": "The payee's bank (transfer).",
    "event.counterparty.name": "The payee's name (transfer).",
    "event.counterparty.first_seen": "The date this customer first paid this payee, or null if never (transfer).",
    "event.agent_id": "The MFS agent who paid the cash out.",
    "event.card_id": "The card used (card payment).",
    "event.merchant.id": "The merchant (card payment).",
    "event.merchant.category": "What the merchant sells, e.g. GROCERY (card payment).",
    "event.merchant.country": "The merchant's country, e.g. BD (card payment).",
    "event.entry_mode": "How the card was used: ONLINE or POS.",
    "event.biller_category": "What kind of bill, e.g. ELECTRICITY (bill payment).",
    "event.source": "Who paid the salary (salary credit).",
    "event.source_country": "Where the remittance came from (incoming remittance).",
    "event.success": "Whether the login worked (login).",
    "event.old_device_id": "The device before the change (device change).",
    "event.new_device_id": "The device after the change (device change).",
    "event.method": "How the password was reset, e.g. SMS_OTP or CALL_CENTER (password reset).",
    "event.beneficiary.account_id": "The account saved as a payee (beneficiary add).",
    "event.beneficiary.bank": "The saved payee's bank (beneficiary add).",
    "event.beneficiary.name": "The saved payee's name (beneficiary add).",
    "event.ref_seq": "The seq of the earlier event the verdict is about (analyst verdict).",
    "event.verdict": "FRAUD or LEGIT (analyst verdict).",
}

# ---------------------------------------------------------------------------------------------------------------
# Built-in facts (8)
# ---------------------------------------------------------------------------------------------------------------
BUILTIN_FACTS: dict[str, str] = {
    "account.balance": "What the customer could still spend from account_id just before this event. "
                       "Money-out events only.",
    "txn.hour": "The hour a clock in Dhaka showed when the event happened, 0-23. Money-out events only.",
    "txn.geo_is_home": "Whether geo is exactly customer.home_geo. Money-out events that carry a geo; "
                       "missing on the others.",
    "txn.amount_pct_of_monthly_avg": "floor(amount x 100 / max(1, avg_monthly_out)). Money-out events only.",
    "counterparty.is_new": "Whether this is a transfer to a payee this customer has never paid before: "
                           "first_seen is null. Transfers only; missing on every other event.",
    "counterparty.first_seen_days": "How many days ago, counted on a calendar in Dhaka, the customer first paid "
                                    "this payee. Missing if first_seen is null. Transfers only.",
    "counterparty.confirmed_fraud": "Whether the bank's analysts have confirmed this payee as a fraudster "
                                    "(a FRAUD verdict on an earlier transfer to it). Transfers only.",
    "counterparty.mins_since_beneficiary_add": "Full minutes that had passed, when this event happened, since this "
                                               "customer last added this payee as a beneficiary "
                                               "(beneficiary.account_id equal to counterparty.account_id). "
                                               "Missing if never. Transfers only.",
}

# ---------------------------------------------------------------------------------------------------------------
# Features (49 after expanding {N})
# ---------------------------------------------------------------------------------------------------------------
_card_count = ("Number of earlier card payments (CARD_TXN) of the same card (card_id), {win}. "
               + _NOCUR + " 0 if none.")

FEATURES: dict[str, str] = {
    "f.agents_90m": "Number of different values of event.agent_id (values of different types differ) among the "
                    f"earlier MFS cash-outs (MFS_CASHOUT) of the same account (account_id), {_w(90)}. "
                    f"{_CUR} 0 if none.",
    "f.bills_20m": f"Number of earlier bill payments (BILL_PAY) of the same account (account_id), {_w(20)}. "
                   f"{_NOCUR} 0 if none.",
    "f.card_30m": _card_count.format(win=_w(30)),
    "f.card_cnt_5m": _card_count.format(win=_w(5)),
    "f.card_count_10m": _card_count.format(win=_w(10)),
    "f.card_max_120m": "Largest event.amount among the earlier card payments (CARD_TXN) of the same card "
                       f"(card_id), {_w(120)}. {_CUR} Missing if none.",
    "f.card_max_30m": "Largest event.amount among the earlier card payments (CARD_TXN) of the same card "
                      f"(card_id), {_w(30)}. {_NOCUR} Missing if none.",
    "f.card_txn_15m": _card_count.format(win=_w(15)),
    "f.cash_count_60m": "Number of earlier MFS cash-outs (MFS_CASHOUT) of the same customer (customer.id), "
                        f"{_w(60)}. {_NOCUR} 0 if none.",
    "f.cash_max_45m": "Largest event.amount among the earlier MFS cash-outs (MFS_CASHOUT) of the same account "
                      f"(account_id), {_w(45)}. {_NOCUR} Missing if none.",
    "f.cashouts_10m": "Number of earlier MFS cash-outs (MFS_CASHOUT) of the same account (account_id), "
                      f"{_w(10)}. {_NOCUR} 0 if none.",
    "f.cp_senders_30m": "Number of different values of event.account_id (values of different types differ) among "
                        "the earlier transfers (TRANSFER) of the same payee account (counterparty.account_id), "
                        f"{_w(30)}. {_CUR} 0 if none.",
    "f.cust_amt_60m": "Sum of event.amount over the earlier transfers or logins (TRANSFER, LOGIN) of the same "
                      f"customer (customer.id), {_w(60)}; events without event.amount are skipped. {_NOCUR} "
                      "0 if none.",
    "f.dev_big_60m": "Number of earlier transfers or MFS cash-outs (TRANSFER, MFS_CASHOUT) of the same device "
                     f"(device_id) whose event.amount is at least 10000, {_w(60)}. {_NOCUR} 0 if none.",
    "f.dev_fail_30m": "Number of earlier logins (LOGIN) of the same device (device_id) whose event.success equals "
                      f"false, {_w(30)}. {_NOCUR} 0 if none.",
    "f.dev_people_60m": "Number of different values of event.customer.id (values of different types differ) among "
                        "the earlier logins or transfers (LOGIN, TRANSFER) of the same device (device_id), "
                        f"{_w(60)}. {_NOCUR} 0 if none.",
    "f.devices_60m": "Number of different values of event.device_id (values of different types differ) among the "
                     f"earlier logins (LOGIN) of the same customer (customer.id), {_w(60)}. {_NOCUR} 0 if none.",
    "f.failed_25m": "Number of earlier logins (LOGIN) of the same customer (customer.id) whose event.success "
                    f"equals false, {_w(25)}. {_NOCUR} 0 if none.",
    **{
        f"f.failed_logins_{n}m": "Number of earlier logins (LOGIN) of the same customer (customer.id) whose "
                                 f"event.success equals false, {_w(n)}. {_NOCUR} 0 if none."
        for n in (20, 30, 45, 60)
    },
    "f.last_memo": "The event.memo of the latest earlier event among the transfers (TRANSFER) of the same account "
                   "(account_id). Missing if there is none, or if that event has no event.memo.",
    "f.last_out_memo": "The event.memo of the latest earlier event among the transfers or MFS cash-outs "
                       "(TRANSFER, MFS_CASHOUT) of the same account (account_id). Missing if there is none, or if "
                       "that event has no event.memo.",
    "f.last_reset_method": "The event.method of the latest earlier event among the password resets "
                           "(PASSWORD_RESET) of the same customer (customer.id). Missing if there is none, or if "
                           "that event has no event.method.",
    "f.mins_since_device_change": "Whole minutes, rounded down, from the latest earlier event among the device "
                                  "changes (DEVICE_CHANGE) of the same customer (customer.id) to this event. "
                                  "Missing if there is none.",
    "f.mins_since_fail": "Whole minutes, rounded down, from the latest earlier event among the logins (LOGIN) of "
                         "the same customer (customer.id) whose event.success equals false to this event. "
                         "Missing if there is none.",
    "f.mins_since_login": "Whole minutes, rounded down, from the latest earlier event among the logins (LOGIN) of "
                          "the same customer (customer.id) whose event.success equals true to this event. "
                          "Missing if there is none.",
    "f.mins_since_out": f"Whole minutes, rounded down, from the latest earlier event among the {_OUT4} of the same "
                        "account (account_id) to this event. Missing if there is none.",
    "f.mins_since_reset": "Whole minutes, rounded down, from the latest earlier event among the password resets "
                          "(PASSWORD_RESET) of the same customer (customer.id) to this event. "
                          "Missing if there is none.",
    "f.mins_since_sim_swap": "Whole minutes, rounded down, from the latest earlier event among the SIM swaps "
                             "(SIM_SWAP) of the same customer (customer.id) to this event. Missing if there is none.",
    "f.new_device": "The event.new_device_id of the latest earlier event among the device changes (DEVICE_CHANGE) "
                    "of the same customer (customer.id). Missing if there is none, or if that event has no "
                    "event.new_device_id.",
    "f.out_cnt_60m": f"Number of earlier {_OUT4} of the same account (account_id), {_w(60)}. {_NOCUR} 0 if none.",
    **{
        f"f.out_count_{n}m": f"Number of earlier {_OUT4} of the same account (account_id), {_w(n)}. {_NOCUR} "
                             "0 if none."
        for n in (10, 15, 20, 25, 30)
    },
    "f.out_new_sum_90m": "Sum of event.amount over the earlier transfers (TRANSFER) of the same account "
                         "(account_id) whose event.counterparty.first_seen is missing or null, "
                         f"{_w(90)}; events without event.amount are skipped. {_NOCUR} 0 if none.",
    "f.out_sum_30m_inc": f"Sum of event.amount over the earlier {_OUT4} of the same account (account_id), "
                         f"{_w(30)}; events without event.amount are skipped. {_CUR} 0 if none.",
    **{
        f"f.out_sum_{n}m": f"Sum of event.amount over the earlier {_OUT4} of the same account (account_id), "
                           f"{_w(n)}; events without event.amount are skipped. {_NOCUR} 0 if none."
        for n in (15, 30, 60, 90)
    },
    "f.payers_60m": "Number of different values of event.account_id (values of different types differ) among the "
                    "earlier transfers (TRANSFER) of the same payee account (counterparty.account_id), "
                    f"{_w(60)}. {_NOCUR} 0 if none.",
    "f.senders_15m": "Number of different values of event.account_id (values of different types differ) among the "
                     "earlier transfers (TRANSFER) of the same payee account (counterparty.account_id), "
                     f"{_w(15)}. {_CUR} 0 if none.",
    "f.senders_to_cp_60m": "Number of different values of event.account_id (values of different types differ) "
                           "among the earlier transfers (TRANSFER) of the same payee account "
                           f"(counterparty.account_id), {_w(60)}. {_CUR} 0 if none.",
    "f.small_card_10m": "Number of earlier card payments (CARD_TXN) of the same card (card_id) whose event.amount "
                        f"is at most 100, {_w(10)}. {_NOCUR} 0 if none.",
    "f.tr_max_60m": "Largest event.amount among the earlier transfers (TRANSFER) of the same account (account_id), "
                    f"{_w(60)}. {_NOCUR} Missing if none.",
}

ALL_KEYWORDS: frozenset[str] = frozenset(EVENT_FIELDS) | frozenset(BUILTIN_FACTS) | frozenset(FEATURES)

DECISIONS = ("APPROVE", "HOLD", "DECLINE")
REASONS = ("ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
           "CARD_TESTING", "DORMANT_REACTIVATION", "NONE")
OPERATORS = ("eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing")
UNDEFINED_PREFIX = "UNDEFINED:"

# Published enums (useful for the prompt and the guards; not part of the contract).
ENUMS: dict[str, tuple[str, ...]] = {
    "event.type": ("SESSION_START", "RULES_UPDATE", "SESSION_END", "ANALYST_VERDICT", "LOGIN", "DEVICE_CHANGE",
                   "SIM_SWAP", "PASSWORD_RESET", "BENEFICIARY_ADD", "SALARY_CREDIT", "REMITTANCE_IN", "TRANSFER",
                   "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"),
    "event.rail": ("NPSB", "BEFTN", "RTGS", "INTERNAL"),
    "event.customer.segment": ("STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"),
    "event.customer.age_band": ("18-25", "26-35", "36-45", "46-59", "60+"),
    "event.entry_mode": ("ONLINE", "POS"),
    "event.verdict": ("FRAUD", "LEGIT"),
}
