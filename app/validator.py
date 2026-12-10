from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from app.models import (
    MONEY_IN_TYPES,
    MONEY_OUT_TYPES,
    VALID_AGE_BANDS,
    VALID_ENTRY_MODES,
    VALID_EVENT_TYPES,
    VALID_RAILS,
    VALID_SEGMENTS,
    VALID_VERDICTS,
)

if TYPE_CHECKING:
    from app.session import Session

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ValidationError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(self.message)


def _is_strict_int(val: Any) -> bool:
    return type(val) is int


def _is_nonempty_str(val: Any) -> bool:
    return type(val) is str and len(val) > 0


def _parse_ts(val: Any) -> datetime:
    if type(val) is not str or not _TS_RE.match(val):
        raise ValidationError("INVALID_FIELD", "Invalid timestamp format")
    try:
        return datetime.fromisoformat(val)
    except ValueError as exc:
        raise ValidationError("INVALID_FIELD", "Invalid timestamp value") from exc


def _parse_date(val: Any) -> date:
    if type(val) is not str or not _DATE_RE.match(val):
        raise ValidationError("INVALID_FIELD", "Invalid date format")
    try:
        return date.fromisoformat(val)
    except ValueError as exc:
        raise ValidationError("INVALID_FIELD", "Invalid date value") from exc


def _require_fields(obj: dict[str, Any], fields: tuple[str, ...]) -> None:
    for f in fields:
        if f not in obj or obj[f] is None:
            raise ValidationError("MISSING_FIELD", f"Missing required field: {f}")


def _validate_customer(customer: Any) -> None:
    if type(customer) is not dict:
        raise ValidationError("INVALID_FIELD", "customer must be an object")
    _require_fields(
        customer,
        (
            "id",
            "home_geo",
            "segment",
            "age_band",
            "account_age_days",
            "last_active_days",
            "avg_monthly_out",
        ),
    )
    if not _is_nonempty_str(customer["id"]):
        raise ValidationError("INVALID_FIELD", "customer.id must be a non-empty string")
    if not _is_nonempty_str(customer["home_geo"]):
        raise ValidationError("INVALID_FIELD", "customer.home_geo must be a non-empty string")
    if customer["segment"] not in VALID_SEGMENTS:
        raise ValidationError("INVALID_FIELD", "Invalid customer.segment")
    if customer["age_band"] not in VALID_AGE_BANDS:
        raise ValidationError("INVALID_FIELD", "Invalid customer.age_band")
    for int_field in ("account_age_days", "last_active_days", "avg_monthly_out"):
        v = customer[int_field]
        if not _is_strict_int(v) or v < 0:
            raise ValidationError("INVALID_FIELD", f"customer.{int_field} must be int >= 0")


def _validate_ruleset(ruleset: Any) -> None:
    if type(ruleset) is not dict:
        raise ValidationError("INVALID_FIELD", "rules must be an object")
    _require_fields(ruleset, ("rules",))
    if type(ruleset["rules"]) is not list:
        raise ValidationError("INVALID_FIELD", "rules.rules must be a list")


def parse_and_validate(raw_body: bytes, sessions: dict[str, Session]) -> tuple[dict[str, Any], datetime, datetime]:
    # 1. Body parse
    try:
        data = json.loads(raw_body)
    except Exception as exc:
        raise ValidationError("MALFORMED_JSON", "Malformed JSON body") from exc

    if type(data) is not dict:
        raise ValidationError("MALFORMED_JSON", "Top-level JSON must be an object")

    # 2. Envelope required keys
    _require_fields(data, ("session_id", "seq", "type", "ts", "received_at"))

    # 3. Envelope types
    if not _is_nonempty_str(data["session_id"]):
        raise ValidationError("INVALID_FIELD", "session_id must be a non-empty string")

    seq = data["seq"]
    if not _is_strict_int(seq) or seq < 1:
        raise ValidationError("INVALID_FIELD", "seq must be an integer >= 1")

    ev_type = data["type"]
    if type(ev_type) is not str:
        raise ValidationError("INVALID_FIELD", "type must be a string")
    if ev_type not in VALID_EVENT_TYPES:
        raise ValidationError("UNKNOWN_TYPE", f"Unknown event type: {ev_type}")

    ts_dt = _parse_ts(data["ts"])
    recv_dt = _parse_ts(data["received_at"])
    if recv_dt < ts_dt:
        raise ValidationError("INVALID_FIELD", "received_at must be >= ts")

    # 4. Session check
    session_id = data["session_id"]
    session = sessions.get(session_id)
    if ev_type != "SESSION_START" and session is None:
        raise ValidationError("UNKNOWN_SESSION", f"Unknown session: {session_id}")

    # 5 & 6. Event-specific required fields, types & enums
    if ev_type == "TRANSFER":
        _require_fields(data, ("account_id", "amount", "rail", "device_id", "geo", "customer", "counterparty"))
        if "memo" in data and data["memo"] is not None and type(data["memo"]) is not str:
            raise ValidationError("INVALID_FIELD", "memo must be a string")
        if not _is_nonempty_str(data["account_id"]):
            raise ValidationError("INVALID_FIELD", "account_id must be a non-empty string")
        if not _is_strict_int(data["amount"]) or data["amount"] <= 0:
            raise ValidationError("INVALID_FIELD", "amount must be int > 0")
        if data["rail"] not in VALID_RAILS:
            raise ValidationError("INVALID_FIELD", "Invalid rail")
        if not _is_nonempty_str(data["device_id"]):
            raise ValidationError("INVALID_FIELD", "device_id must be a non-empty string")
        if not _is_nonempty_str(data["geo"]):
            raise ValidationError("INVALID_FIELD", "geo must be a non-empty string")
        _validate_customer(data["customer"])

        cp = data["counterparty"]
        if type(cp) is not dict:
            raise ValidationError("INVALID_FIELD", "counterparty must be an object")
        _require_fields(cp, ("account_id", "bank", "name"))
        if not _is_nonempty_str(cp["account_id"]):
            raise ValidationError("INVALID_FIELD", "counterparty.account_id must be a non-empty string")
        if type(cp["bank"]) is not str or type(cp["name"]) is not str:
            raise ValidationError("INVALID_FIELD", "counterparty.bank and name must be strings")
        if "first_seen" not in cp:
            raise ValidationError("MISSING_FIELD", "Missing required field: counterparty.first_seen")
        if cp["first_seen"] is not None:
            _parse_date(cp["first_seen"])

    elif ev_type == "MFS_CASHOUT":
        _require_fields(data, ("account_id", "amount", "agent_id", "geo", "customer"))
        if "memo" in data and data["memo"] is not None and type(data["memo"]) is not str:
            raise ValidationError("INVALID_FIELD", "memo must be a string")
        if not _is_nonempty_str(data["account_id"]):
            raise ValidationError("INVALID_FIELD", "account_id must be a non-empty string")
        if not _is_strict_int(data["amount"]) or data["amount"] <= 0:
            raise ValidationError("INVALID_FIELD", "amount must be int > 0")
        if not _is_nonempty_str(data["agent_id"]):
            raise ValidationError("INVALID_FIELD", "agent_id must be a non-empty string")
        if not _is_nonempty_str(data["geo"]):
            raise ValidationError("INVALID_FIELD", "geo must be a non-empty string")
        _validate_customer(data["customer"])

    elif ev_type == "CARD_TXN":
        _require_fields(data, ("account_id", "amount", "card_id", "merchant", "entry_mode", "customer"))
        if not _is_nonempty_str(data["account_id"]):
            raise ValidationError("INVALID_FIELD", "account_id must be a non-empty string")
        if not _is_strict_int(data["amount"]) or data["amount"] <= 0:
            raise ValidationError("INVALID_FIELD", "amount must be int > 0")
        if not _is_nonempty_str(data["card_id"]):
            raise ValidationError("INVALID_FIELD", "card_id must be a non-empty string")
        m = data["merchant"]
        if type(m) is not dict:
            raise ValidationError("INVALID_FIELD", "merchant must be an object")
        _require_fields(m, ("id", "category", "country"))
        if type(m["id"]) is not str or type(m["category"]) is not str or type(m["country"]) is not str:
            raise ValidationError("INVALID_FIELD", "merchant fields must be strings")
        if data["entry_mode"] not in VALID_ENTRY_MODES:
            raise ValidationError("INVALID_FIELD", "Invalid entry_mode")
        _validate_customer(data["customer"])

    elif ev_type == "BILL_PAY":
        _require_fields(data, ("account_id", "amount", "biller_category", "customer"))
        if not _is_nonempty_str(data["account_id"]):
            raise ValidationError("INVALID_FIELD", "account_id must be a non-empty string")
        if not _is_strict_int(data["amount"]) or data["amount"] <= 0:
            raise ValidationError("INVALID_FIELD", "amount must be int > 0")
        if not _is_nonempty_str(data["biller_category"]):
            raise ValidationError("INVALID_FIELD", "biller_category must be a non-empty string")
        _validate_customer(data["customer"])

    elif ev_type == "SALARY_CREDIT":
        _require_fields(data, ("account_id", "amount", "customer", "source"))
        if not _is_nonempty_str(data["account_id"]):
            raise ValidationError("INVALID_FIELD", "account_id must be a non-empty string")
        if not _is_strict_int(data["amount"]) or data["amount"] <= 0:
            raise ValidationError("INVALID_FIELD", "amount must be int > 0")
        if not _is_nonempty_str(data["source"]):
            raise ValidationError("INVALID_FIELD", "source must be a non-empty string")
        _validate_customer(data["customer"])

    elif ev_type == "REMITTANCE_IN":
        _require_fields(data, ("account_id", "amount", "customer", "source_country"))
        if not _is_nonempty_str(data["account_id"]):
            raise ValidationError("INVALID_FIELD", "account_id must be a non-empty string")
        if not _is_strict_int(data["amount"]) or data["amount"] <= 0:
            raise ValidationError("INVALID_FIELD", "amount must be int > 0")
        if not _is_nonempty_str(data["source_country"]):
            raise ValidationError("INVALID_FIELD", "source_country must be a non-empty string")
        _validate_customer(data["customer"])

    elif ev_type == "LOGIN":
        _require_fields(data, ("customer", "device_id", "geo", "success"))
        _validate_customer(data["customer"])
        if not _is_nonempty_str(data["device_id"]) or not _is_nonempty_str(data["geo"]):
            raise ValidationError("INVALID_FIELD", "device_id and geo must be non-empty strings")
        if type(data["success"]) is not bool:
            raise ValidationError("INVALID_FIELD", "success must be a boolean")

    elif ev_type == "DEVICE_CHANGE":
        _require_fields(data, ("customer", "old_device_id", "new_device_id"))
        _validate_customer(data["customer"])
        if not _is_nonempty_str(data["old_device_id"]) or not _is_nonempty_str(data["new_device_id"]):
            raise ValidationError("INVALID_FIELD", "old_device_id and new_device_id must be non-empty strings")

    elif ev_type == "PASSWORD_RESET":
        _require_fields(data, ("customer", "device_id", "method"))
        _validate_customer(data["customer"])
        if not _is_nonempty_str(data["device_id"]) or not _is_nonempty_str(data["method"]):
            raise ValidationError("INVALID_FIELD", "device_id and method must be non-empty strings")

    elif ev_type == "SIM_SWAP":
        _require_fields(data, ("customer",))
        _validate_customer(data["customer"])

    elif ev_type == "BENEFICIARY_ADD":
        _require_fields(data, ("customer", "beneficiary"))
        _validate_customer(data["customer"])
        ben = data["beneficiary"]
        if type(ben) is not dict:
            raise ValidationError("INVALID_FIELD", "beneficiary must be an object")
        _require_fields(ben, ("account_id", "bank", "name"))
        if not _is_nonempty_str(ben["account_id"]):
            raise ValidationError("INVALID_FIELD", "beneficiary.account_id must be a non-empty string")
        if type(ben["bank"]) is not str or type(ben["name"]) is not str:
            raise ValidationError("INVALID_FIELD", "beneficiary.bank and name must be strings")

    elif ev_type == "ANALYST_VERDICT":
        _require_fields(data, ("ref_seq", "verdict"))
        if not _is_strict_int(data["ref_seq"]) or data["ref_seq"] < 1:
            raise ValidationError("INVALID_FIELD", "ref_seq must be int >= 1")
        if data["verdict"] not in VALID_VERDICTS:
            raise ValidationError("INVALID_FIELD", "Invalid verdict")

    elif ev_type == "SESSION_START":
        _require_fields(data, ("config",))
        cfg = data["config"]
        if type(cfg) is not dict:
            raise ValidationError("INVALID_FIELD", "config must be an object")
        _require_fields(
            cfg,
            ("night_start", "night_end", "accounts", "rules", "hold_capacity_per_hour", "gap_timeout_ms"),
        )
        _parse_ts(cfg["night_start"])
        _parse_ts(cfg["night_end"])
        if not _is_strict_int(cfg["hold_capacity_per_hour"]) or cfg["hold_capacity_per_hour"] < 0:
            raise ValidationError("INVALID_FIELD", "hold_capacity_per_hour must be int >= 0")
        if not _is_strict_int(cfg["gap_timeout_ms"]) or cfg["gap_timeout_ms"] < 0:
            raise ValidationError("INVALID_FIELD", "gap_timeout_ms must be int >= 0")

        accounts = cfg["accounts"]
        if type(accounts) is list:
            for item in accounts:
                if type(item) is not dict:
                    raise ValidationError("INVALID_FIELD", "accounts item must be an object")
                _require_fields(item, ("account_id", "customer_id", "balance"))
                if (
                    not _is_nonempty_str(item["account_id"])
                    or not _is_nonempty_str(item["customer_id"])
                    or not _is_strict_int(item["balance"])
                    or item["balance"] < 0
                ):
                    raise ValidationError("INVALID_FIELD", "invalid account entry")
        elif type(accounts) is dict:
            for acc_id, bal in accounts.items():
                if not _is_nonempty_str(acc_id) or not _is_strict_int(bal) or bal < 0:
                    raise ValidationError("INVALID_FIELD", "accounts must map account_id to int >= 0")
        else:
            raise ValidationError("INVALID_FIELD", "config.accounts must be a list or object")

        _validate_ruleset(cfg["rules"])

    elif ev_type == "RULES_UPDATE":
        _require_fields(data, ("rules",))
        _validate_ruleset(data["rules"])

    # 7. Account check (for money events)
    if session is not None and (ev_type in MONEY_OUT_TYPES or ev_type in MONEY_IN_TYPES):
        acc_id = data["account_id"]
        if acc_id not in session.ledger.accounts:
            raise ValidationError("UNKNOWN_ACCOUNT", f"Unknown account: {acc_id}")
        if ev_type == "TRANSFER" and data["rail"] == "INTERNAL":
            cp_acc = data["counterparty"]["account_id"]
            if cp_acc not in session.ledger.accounts:
                raise ValidationError("UNKNOWN_ACCOUNT", f"Unknown counterparty account: {cp_acc}")

    return data, ts_dt, recv_dt
