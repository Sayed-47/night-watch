from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable

from app.ledger import Ledger
from app.models import BUILTIN_FACTS, MONEY_OUT_TYPES


def _get_nested(obj: dict[str, Any], path: str) -> Any:
    cur: Any = obj
    for part in path.split("."):
        if type(cur) is not dict or part not in cur:
            return None
        cur = cur[part]
    return cur


@dataclass(frozen=True, slots=True)
class FeatureSpec:
    name: str
    kind: str  # "count", "sum", "max", "distinct", "mins_since", "last"
    window_min: int | None
    include_current: bool
    key_path: str | None
    event_types: frozenset[str]
    value_path: str | None = None
    predicate: Callable[[dict[str, Any]], bool] | None = None
    empty_value: Any = 0


def _is_new_cp_transfer(ev: dict[str, Any]) -> bool:
    return _get_nested(ev, "counterparty.first_seen") is None


def _is_failed_login(ev: dict[str, Any]) -> bool:
    return ev.get("success") is False


def _is_success_login(ev: dict[str, Any]) -> bool:
    return ev.get("success") is True


def _is_big_amount(ev: dict[str, Any]) -> bool:
    amt = ev.get("amount")
    return type(amt) is int and amt >= 10000


def _is_small_amount(ev: dict[str, Any]) -> bool:
    amt = ev.get("amount")
    return type(amt) is int and amt <= 100


def _has_amount(ev: dict[str, Any]) -> bool:
    return type(ev.get("amount")) is int


# Complete 49-entry Feature Registry matching Rule Language §2
_SPECS_LIST: list[FeatureSpec] = [
    # --- 6 features that INCLUDE current event ---
    FeatureSpec("f.agents_90m", "distinct", 90, True, "account_id", frozenset({"MFS_CASHOUT"}), value_path="agent_id", empty_value=0),
    FeatureSpec("f.card_max_120m", "max", 120, True, "card_id", frozenset({"CARD_TXN"}), value_path="amount", empty_value=None),
    FeatureSpec("f.cp_senders_30m", "distinct", 30, True, "counterparty.account_id", frozenset({"TRANSFER"}), value_path="account_id", empty_value=0),
    FeatureSpec("f.out_sum_30m_inc", "sum", 30, True, "account_id", MONEY_OUT_TYPES, value_path="amount", empty_value=0),
    FeatureSpec("f.senders_15m", "distinct", 15, True, "counterparty.account_id", frozenset({"TRANSFER"}), value_path="account_id", empty_value=0),
    FeatureSpec("f.senders_to_cp_60m", "distinct", 60, True, "counterparty.account_id", frozenset({"TRANSFER"}), value_path="account_id", empty_value=0),

    # --- Bill / Card / Cashout counts & maxes ---
    FeatureSpec("f.bills_20m", "count", 20, False, "account_id", frozenset({"BILL_PAY"}), empty_value=0),
    FeatureSpec("f.card_30m", "count", 30, False, "card_id", frozenset({"CARD_TXN"}), empty_value=0),
    FeatureSpec("f.card_cnt_5m", "count", 5, False, "card_id", frozenset({"CARD_TXN"}), empty_value=0),
    FeatureSpec("f.card_count_10m", "count", 10, False, "card_id", frozenset({"CARD_TXN"}), empty_value=0),
    FeatureSpec("f.card_max_30m", "max", 30, False, "card_id", frozenset({"CARD_TXN"}), value_path="amount", empty_value=None),
    FeatureSpec("f.card_txn_15m", "count", 15, False, "card_id", frozenset({"CARD_TXN"}), empty_value=0),
    FeatureSpec("f.small_card_10m", "count", 10, False, "card_id", frozenset({"CARD_TXN"}), predicate=_is_small_amount, empty_value=0),

    FeatureSpec("f.cash_count_60m", "count", 60, False, "customer.id", frozenset({"MFS_CASHOUT"}), empty_value=0),
    FeatureSpec("f.cash_max_45m", "max", 45, False, "account_id", frozenset({"MFS_CASHOUT"}), value_path="amount", empty_value=None),
    FeatureSpec("f.cashouts_10m", "count", 10, False, "account_id", frozenset({"MFS_CASHOUT"}), empty_value=0),

    # --- Customer / Device / Login features ---
    FeatureSpec("f.cust_amt_60m", "sum", 60, False, "customer.id", frozenset({"TRANSFER", "LOGIN"}), value_path="amount", predicate=_has_amount, empty_value=0),
    FeatureSpec("f.dev_big_60m", "count", 60, False, "device_id", frozenset({"TRANSFER", "MFS_CASHOUT"}), predicate=_is_big_amount, empty_value=0),
    FeatureSpec("f.dev_fail_30m", "count", 30, False, "device_id", frozenset({"LOGIN"}), predicate=_is_failed_login, empty_value=0),
    FeatureSpec("f.dev_people_60m", "distinct", 60, False, "device_id", frozenset({"LOGIN", "TRANSFER"}), value_path="customer.id", empty_value=0),
    FeatureSpec("f.devices_60m", "distinct", 60, False, "customer.id", frozenset({"LOGIN"}), value_path="device_id", empty_value=0),
    FeatureSpec("f.failed_25m", "count", 25, False, "customer.id", frozenset({"LOGIN"}), predicate=_is_failed_login, empty_value=0),
    FeatureSpec("f.failed_logins_20m", "count", 20, False, "customer.id", frozenset({"LOGIN"}), predicate=_is_failed_login, empty_value=0),
    FeatureSpec("f.failed_logins_30m", "count", 30, False, "customer.id", frozenset({"LOGIN"}), predicate=_is_failed_login, empty_value=0),
    FeatureSpec("f.failed_logins_45m", "count", 45, False, "customer.id", frozenset({"LOGIN"}), predicate=_is_failed_login, empty_value=0),
    FeatureSpec("f.failed_logins_60m", "count", 60, False, "customer.id", frozenset({"LOGIN"}), predicate=_is_failed_login, empty_value=0),

    # --- Last value features ---
    FeatureSpec("f.last_memo", "last", None, False, "account_id", frozenset({"TRANSFER"}), value_path="memo", empty_value=None),
    FeatureSpec("f.last_out_memo", "last", None, False, "account_id", frozenset({"TRANSFER", "MFS_CASHOUT"}), value_path="memo", empty_value=None),
    FeatureSpec("f.last_reset_method", "last", None, False, "customer.id", frozenset({"PASSWORD_RESET"}), value_path="method", empty_value=None),
    FeatureSpec("f.new_device", "last", None, False, "customer.id", frozenset({"DEVICE_CHANGE"}), value_path="new_device_id", empty_value=None),

    # --- mins_since_* features ---
    FeatureSpec("f.mins_since_device_change", "mins_since", None, False, "customer.id", frozenset({"DEVICE_CHANGE"}), empty_value=None),
    FeatureSpec("f.mins_since_fail", "mins_since", None, False, "customer.id", frozenset({"LOGIN"}), predicate=_is_failed_login, empty_value=None),
    FeatureSpec("f.mins_since_login", "mins_since", None, False, "customer.id", frozenset({"LOGIN"}), predicate=_is_success_login, empty_value=None),
    FeatureSpec("f.mins_since_out", "mins_since", None, False, "account_id", MONEY_OUT_TYPES, empty_value=None),
    FeatureSpec("f.mins_since_reset", "mins_since", None, False, "customer.id", frozenset({"PASSWORD_RESET"}), empty_value=None),
    FeatureSpec("f.mins_since_sim_swap", "mins_since", None, False, "customer.id", frozenset({"SIM_SWAP"}), empty_value=None),

    # --- Outgoing count / sum / max / payers ---
    FeatureSpec("f.out_cnt_60m", "count", 60, False, "account_id", MONEY_OUT_TYPES, empty_value=0),
    FeatureSpec("f.out_count_10m", "count", 10, False, "account_id", MONEY_OUT_TYPES, empty_value=0),
    FeatureSpec("f.out_count_15m", "count", 15, False, "account_id", MONEY_OUT_TYPES, empty_value=0),
    FeatureSpec("f.out_count_20m", "count", 20, False, "account_id", MONEY_OUT_TYPES, empty_value=0),
    FeatureSpec("f.out_count_25m", "count", 25, False, "account_id", MONEY_OUT_TYPES, empty_value=0),
    FeatureSpec("f.out_count_30m", "count", 30, False, "account_id", MONEY_OUT_TYPES, empty_value=0),
    FeatureSpec("f.out_new_sum_90m", "sum", 90, False, "account_id", frozenset({"TRANSFER"}), value_path="amount", predicate=_is_new_cp_transfer, empty_value=0),
    FeatureSpec("f.out_sum_15m", "sum", 15, False, "account_id", MONEY_OUT_TYPES, value_path="amount", empty_value=0),
    FeatureSpec("f.out_sum_30m", "sum", 30, False, "account_id", MONEY_OUT_TYPES, value_path="amount", empty_value=0),
    FeatureSpec("f.out_sum_60m", "sum", 60, False, "account_id", MONEY_OUT_TYPES, value_path="amount", empty_value=0),
    FeatureSpec("f.out_sum_90m", "sum", 90, False, "account_id", MONEY_OUT_TYPES, value_path="amount", empty_value=0),
    FeatureSpec("f.payers_60m", "distinct", 60, False, "counterparty.account_id", frozenset({"TRANSFER"}), value_path="account_id", empty_value=0),
    FeatureSpec("f.tr_max_60m", "max", 60, False, "account_id", frozenset({"TRANSFER"}), value_path="amount", empty_value=None),
]

FEATURE_SPECS: dict[str, FeatureSpec] = {s.name: s for s in _SPECS_LIST}


def compute_builtin_fact(
    name: str,
    event: dict[str, Any],
    ts_dt: datetime,
    ledger: Ledger,
) -> Any:
    ev_type = event["type"]

    if name == "account.balance":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        return ledger.accounts[event["account_id"]]

    if name == "txn.hour":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        return ts_dt.hour

    if name == "txn.geo_is_home":
        if ev_type not in MONEY_OUT_TYPES or event.get("geo") is None:
            return None
        return event["geo"] == event["customer"]["home_geo"]

    if name == "txn.amount_pct_of_monthly_avg":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        avg = max(1, event["customer"]["avg_monthly_out"])
        return (event["amount"] * 100) // avg

    if name == "counterparty.is_new":
        if ev_type != "TRANSFER":
            return None
        return event["counterparty"]["first_seen"] is None

    if name == "counterparty.first_seen_days":
        if ev_type != "TRANSFER":
            return None
        fs = event["counterparty"]["first_seen"]
        if fs is None:
            return None
        return (ts_dt.date() - date.fromisoformat(fs)).days

    if name == "counterparty.confirmed_fraud":
        if ev_type != "TRANSFER":
            return None
        return event["counterparty"]["account_id"] in ledger.confirmed_fraud_payees

    if name == "counterparty.mins_since_beneficiary_add":
        if ev_type != "TRANSFER":
            return None
        cust_id = event["customer"]["id"]
        cp_id = event["counterparty"]["account_id"]
        cur_sec = int(ts_dt.timestamp())
        latest_sec: int | None = None
        for past_ev, past_dt in ledger.history:
            if past_ev.get("type") != "BENEFICIARY_ADD":
                continue
            if _get_nested(past_ev, "customer.id") != cust_id:
                continue
            if _get_nested(past_ev, "beneficiary.account_id") != cp_id:
                continue
            p_sec = int(past_dt.timestamp())
            if p_sec <= cur_sec and (latest_sec is None or p_sec > latest_sec):
                latest_sec = p_sec
        if latest_sec is None:
            return None
        return (cur_sec - latest_sec) // 60

    return None


def compute_feature(
    spec: FeatureSpec,
    event: dict[str, Any],
    ts_dt: datetime,
    ledger: Ledger,
) -> Any:
    key_val: Any = None
    if spec.key_path is not None:
        key_val = _get_nested(event, spec.key_path)
        if key_val is None:
            return None

    cur_sec = int(ts_dt.timestamp())
    window_sec = spec.window_min * 60 if spec.window_min is not None else None

    candidates: list[tuple[dict[str, Any], datetime]] = []
    for past_ev, past_dt in ledger.history:
        if past_ev.get("type") not in spec.event_types:
            continue
        if spec.key_path is not None and _get_nested(past_ev, spec.key_path) != key_val:
            continue
        if spec.predicate is not None and not spec.predicate(past_ev):
            continue
        if window_sec is not None:
            diff = cur_sec - int(past_dt.timestamp())
            if diff < 0 or diff > window_sec:
                continue
        candidates.append((past_ev, past_dt))

    if spec.include_current:
        if (
            event.get("type") in spec.event_types
            and (spec.predicate is None or spec.predicate(event))
        ):
            candidates.append((event, ts_dt))

    if not candidates:
        return spec.empty_value

    if spec.kind == "count":
        return len(candidates)

    if spec.kind == "sum":
        total = 0
        for ev, _ in candidates:
            v = _get_nested(ev, spec.value_path or "amount")
            if type(v) is int:
                total += v
        return total

    if spec.kind == "max":
        vals = []
        for ev, _ in candidates:
            v = _get_nested(ev, spec.value_path or "amount")
            if type(v) is int:
                vals.append(v)
        return max(vals) if vals else None

    if spec.kind == "distinct":
        seen: set[tuple[type, Any]] = set()
        for ev, _ in candidates:
            v = _get_nested(ev, spec.value_path or "")
            if v is not None:
                seen.add((type(v), v))
        return len(seen)

    if spec.kind == "mins_since":
        latest_sec = max(int(dt.timestamp()) for _, dt in candidates)
        return (cur_sec - latest_sec) // 60

    if spec.kind == "last":
        last_ev, _ = candidates[-1]
        return _get_nested(last_ev, spec.value_path or "")

    return spec.empty_value


def compute_facts_for_event(
    fact_names: set[str],
    event: dict[str, Any],
    ts_dt: datetime,
    ledger: Ledger,
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name in sorted(fact_names):
        if name in BUILTIN_FACTS:
            result[name] = compute_builtin_fact(name, event, ts_dt, ledger)
        elif name in FEATURE_SPECS:
            result[name] = compute_feature(FEATURE_SPECS[name], event, ts_dt, ledger)
    return result
