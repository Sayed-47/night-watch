from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any


@dataclass(slots=True)
class OpenHold:
    seq: int
    account_id: str
    amount: int
    is_internal: bool
    cp_account_id: str | None


class Ledger:
    def __init__(self) -> None:
        self.accounts: dict[str, int] = {}
        self.frozen_accounts: set[str] = set()
        self.open_holds: dict[int, OpenHold] = {}
        self.holds_in_hour: dict[tuple[date, int], int] = {}
        self.confirmed_fraud_payees: set[str] = set()
        self.events_by_seq: dict[int, tuple[dict[str, Any], datetime]] = {}
        self.history: list[tuple[dict[str, Any], datetime]] = []

    def init_accounts(self, accounts: dict[str, int]) -> None:
        self.accounts = dict(accounts)

    def record_event(self, event: dict[str, Any], ts_dt: datetime) -> None:
        self.events_by_seq[event["seq"]] = (event, ts_dt)
        self.history.append((event, ts_dt))

    def apply_money_in(self, event: dict[str, Any]) -> int:
        acc_id = event["account_id"]
        self.accounts[acc_id] += event["amount"]
        return self.accounts[acc_id]

    def apply_analyst_verdict(self, event: dict[str, Any]) -> None:
        ref_seq = event["ref_seq"]
        verdict = event["verdict"]

        ref_entry = self.events_by_seq.get(ref_seq)
        if verdict == "FRAUD" and ref_entry is not None:
            ref_ev, _ = ref_entry
            if ref_ev.get("type") == "TRANSFER":
                cp_id = ref_ev["counterparty"]["account_id"]
                self.confirmed_fraud_payees.add(cp_id)

        hold = self.open_holds.pop(ref_seq, None)
        if hold is not None:
            if verdict == "FRAUD":
                self.accounts[hold.account_id] += hold.amount
            elif verdict == "LEGIT" and hold.is_internal and hold.cp_account_id is not None:
                self.accounts[hold.cp_account_id] += hold.amount
