"""Balances, holds, freezes and analyst capacity for one night (PS §10)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Account:
    id: str
    customer_id: str
    available: int
    frozen: bool = False


@dataclass
class Hold:
    seq: int
    account_id: str
    amount: int
    internal_to: str | None
    open: bool = True


class Ledger:
    def __init__(self, accounts: list[dict], capacity_per_hour: int):
        self.accounts: dict[str, Account] = {
            a["account_id"]: Account(a["account_id"], a["customer_id"], a["balance"]) for a in accounts
        }
        self.capacity = capacity_per_hour
        self.holds: dict[int, Hold] = {}
        self.holds_per_hour: dict[str, int] = {}

    def credit(self, account_id: str, amount: int) -> None:
        """Money in is always credited, even into a frozen account."""
        self.accounts[account_id].available += amount

    def debit(self, account_id: str, amount: int) -> None:
        self.accounts[account_id].available -= amount

    def hour_full(self, hour: str) -> bool:
        return self.holds_per_hour.get(hour, 0) >= self.capacity

    def reserve(self, seq: int, account_id: str, amount: int, internal_to: str | None, hour: str) -> None:
        """A final HOLD: reserve the amount and use one unit of this hour's analyst capacity."""
        self.accounts[account_id].available -= amount
        self.holds[seq] = Hold(seq, account_id, amount, internal_to)
        self.holds_per_hour[hour] = self.holds_per_hour.get(hour, 0) + 1

    def release(self, seq: int) -> bool:
        """FRAUD verdict on an open hold: the reserved amount returns to the sender."""
        hold = self.holds.get(seq)
        if hold is None or not hold.open:
            return False
        hold.open = False
        self.accounts[hold.account_id].available += hold.amount
        return True

    def capture(self, seq: int) -> bool:
        """LEGIT verdict on an open hold: the reservation becomes a final debit."""
        hold = self.holds.get(seq)
        if hold is None or not hold.open:
            return False
        hold.open = False
        if hold.internal_to is not None:
            self.credit(hold.internal_to, hold.amount)
        return True

    def freeze(self, account_id: str) -> None:
        self.accounts[account_id].frozen = True
