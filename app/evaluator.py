from __future__ import annotations

import unicodedata
from datetime import datetime
from typing import TYPE_CHECKING, Any

from app.features import FEATURE_SPECS, _get_nested, compute_facts_for_event
from app.ledger import OpenHold
from app.models import (
    BUILTIN_FACTS,
    DECISION_SEVERITY,
    MONEY_IN_TYPES,
    MONEY_OUT_TYPES,
    VALID_EVENT_FACTS,
    CompiledRule,
)

if TYPE_CHECKING:
    from app.session import Session


def collect_referenced_facts(rules: list[CompiledRule]) -> set[str]:
    facts: set[str] = set()

    def _walk(node: dict[str, Any]) -> None:
        if "all" in node:
            for child in node["all"]:
                _walk(child)
        elif "any" in node:
            for child in node["any"]:
                _walk(child)
        elif "not" in node:
            _walk(node["not"])
        elif "fact" in node:
            f = node["fact"]
            if f in BUILTIN_FACTS or f in FEATURE_SPECS:
                facts.add(f)

    for r in rules:
        if r.enabled:
            _walk(r.when)
    return facts


def _resolve_fact(fact_name: str, event: dict[str, Any], computed_facts: dict[str, Any]) -> tuple[bool, Any]:
    if fact_name.startswith("event."):
        if fact_name not in VALID_EVENT_FACTS:
            return False, None
        path = fact_name[6:]
        val = _get_nested(event, path)
        if val is None:
            return False, None
        return True, val
    if fact_name in computed_facts:
        val = computed_facts[fact_name]
        if val is None:
            return False, None
        return True, val
    return False, None


def _eval_predicate(node: dict[str, Any], event: dict[str, Any], computed_facts: dict[str, Any]) -> bool:
    op = node["op"]
    present, fact_val = _resolve_fact(node["fact"], event, computed_facts)

    if op == "is_missing":
        return not present or fact_val is None

    if not present or fact_val is None:
        return False

    target = node.get("value")

    if op == "eq":
        return type(fact_val) is type(target) and fact_val == target
    if op == "neq":
        return type(fact_val) is type(target) and fact_val != target
    if op in ("gt", "gte", "lt", "lte"):
        if type(fact_val) is not int or type(target) is not int:
            return False
        if op == "gt":
            return fact_val > target
        if op == "gte":
            return fact_val >= target
        if op == "lt":
            return fact_val < target
        return fact_val <= target
    if op == "in":
        if type(target) is not list:
            return False
        return any(type(fact_val) is type(e) and fact_val == e for e in target)
    if op == "not_in":
        if type(target) is not list:
            return False
        return not any(type(fact_val) is type(e) and fact_val == e for e in target)
    if op == "contains_any":
        if type(fact_val) is not str or type(target) is not list:
            return False
        if not target:
            return False
        haystack = unicodedata.normalize("NFC", fact_val).lower()
        for needle in target:
            if type(needle) is not str:
                return False
            if unicodedata.normalize("NFC", needle).lower() in haystack:
                return True
        return False

    return False


def eval_ast(node: dict[str, Any], event: dict[str, Any], computed_facts: dict[str, Any]) -> bool:
    if "all" in node:
        return all(eval_ast(c, event, computed_facts) for c in node["all"])
    if "any" in node:
        return any(eval_ast(c, event, computed_facts) for c in node["any"])
    if "not" in node:
        return not eval_ast(node["not"], event, computed_facts)
    return _eval_predicate(node, event, computed_facts)


def evaluate_event(session: Session, event: dict[str, Any], ts_dt: datetime) -> dict[str, Any]:
    ev_type = event["type"]
    ledger = session.ledger

    if ev_type in MONEY_IN_TYPES:
        bal = ledger.apply_money_in(event)
        ledger.record_event(event, ts_dt)
        return {
            "decision": "APPROVE",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
            "balance_after": bal,
            "explanation": f"Credited {event['amount']} to {event['account_id']}.",
        }

    if ev_type not in MONEY_OUT_TYPES:
        if ev_type == "ANALYST_VERDICT":
            ledger.apply_analyst_verdict(event)
        ledger.record_event(event, ts_dt)
        return {
            "decision": "ACK",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
        }

    # Money-out pipeline
    acc_id = event["account_id"]
    amount = event["amount"]

    # 1. Frozen
    if acc_id in ledger.frozen_accounts:
        ledger.record_event(event, ts_dt)
        return {
            "decision": "DECLINE",
            "reason_codes": ["ACCOUNT_FROZEN"],
            "matched_rules": [],
            "actions": [],
            "balance_after": ledger.accounts[acc_id],
            "explanation": f"Account {acc_id} is frozen.",
        }

    # 2. Funds
    if ledger.accounts[acc_id] < amount:
        ledger.record_event(event, ts_dt)
        return {
            "decision": "DECLINE",
            "reason_codes": ["INSUFFICIENT_FUNDS"],
            "matched_rules": [],
            "actions": [],
            "balance_after": ledger.accounts[acc_id],
            "explanation": f"Insufficient funds in {acc_id}.",
        }

    # 3. Rule Engine
    enabled_rules = sorted(
        (r for r in session.rules if r.enabled),
        key=lambda r: (r.priority, r.id),
    )
    fact_names = collect_referenced_facts(enabled_rules)
    computed_facts = compute_facts_for_event(fact_names, event, ts_dt, ledger)

    matched: list[CompiledRule] = []
    for rule in enabled_rules:
        if eval_ast(rule.when, event, computed_facts):
            matched.append(rule)
            if rule.stop:
                break

    if not matched:
        decision = session.default.decision
        reason_codes = [session.default.reason]
        matched_ids: list[str] = []
    else:
        matched_ids = [r.id for r in matched]
        best = max(matched, key=lambda r: DECISION_SEVERITY[r.then_decision])
        decision = best.then_decision
        reasons: list[str] = []
        for r in matched:
            if r.then_decision == decision and r.then_reason != "NONE" and r.then_reason not in reasons:
                reasons.append(r.then_reason)
        reason_codes = reasons if reasons else ["NONE"]

    # 4. Hold Capacity
    if decision == "HOLD":
        bucket = (ts_dt.date(), ts_dt.hour)
        used = ledger.holds_in_hour.get(bucket, 0)
        if used >= session.config.hold_capacity_per_hour:
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
        else:
            ledger.holds_in_hour[bucket] = used + 1

    # 5. Freeze
    actions: list[dict[str, Any]] = []
    if decision == "DECLINE" and any(r.then_decision == "DECLINE" and r.freeze for r in matched):
        actions = [{"type": "FREEZE", "account_id": acc_id}]
        ledger.frozen_accounts.add(acc_id)

    # 6. Apply & Store
    is_internal = ev_type == "TRANSFER" and event["rail"] == "INTERNAL"
    cp_acc = event["counterparty"]["account_id"] if ev_type == "TRANSFER" else None

    if decision == "APPROVE":
        ledger.accounts[acc_id] -= amount
        if is_internal and cp_acc is not None:
            ledger.accounts[cp_acc] += amount
    elif decision == "HOLD":
        ledger.accounts[acc_id] -= amount
        ledger.open_holds[event["seq"]] = OpenHold(
            seq=event["seq"],
            account_id=acc_id,
            amount=amount,
            is_internal=is_internal,
            cp_account_id=cp_acc,
        )

    ledger.record_event(event, ts_dt)

    return {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched_ids,
        "actions": actions,
        "balance_after": ledger.accounts[acc_id],
        "facts": computed_facts,
        "explanation": f"Decision {decision} for {ev_type} seq={event['seq']}.",
    }
