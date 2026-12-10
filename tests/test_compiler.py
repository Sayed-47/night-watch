import unicodedata
import pytest

from app.compiler import CompilationError, validate_compiled_payload
from app.evaluator import eval_ast


def test_strict_typing_and_unicode_contains_any():
    # Strict typing: counterparty.is_new eq 1 -> False
    ast_eq = {"fact": "counterparty.is_new", "op": "eq", "value": 1}
    assert eval_ast(ast_eq, {"type": "TRANSFER"}, {"counterparty.is_new": True}) is False

    # Missing fact with not -> True
    ast_not = {"not": {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}}
    assert eval_ast(ast_not, {"type": "TRANSFER"}, {"f.mins_since_sim_swap": None}) is True

    # Bangla Unicode NFC vs NFD + case-insensitive contains_any
    nfc = unicodedata.normalize("NFC", "টাকা")
    nfd = unicodedata.normalize("NFD", "টাকা")
    ast_ca = {"fact": "event.memo", "op": "contains_any", "value": [nfd]}
    assert eval_ast(ast_ca, {"type": "TRANSFER", "memo": f"Send {nfc} now"}, {}) is True

    # Empty contains_any -> False
    assert eval_ast({"fact": "event.memo", "op": "contains_any", "value": []}, {"type": "TRANSFER", "memo": "hi"}, {}) is False


def test_ast_validator_rejects_freeze_on_non_decline():
    with pytest.raises(CompilationError):
        validate_compiled_payload(
            {
                "when": {"fact": "event.amount", "op": "gt", "value": 100},
                "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
                "stop": False,
            }
        )


def test_ast_validator_rejects_unknown_reason():
    with pytest.raises(CompilationError):
        validate_compiled_payload(
            {
                "when": {"fact": "event.amount", "op": "gt", "value": 100},
                "then": {"decision": "HOLD", "reason": "CUSTOM_REASON", "freeze": False},
                "stop": False,
            }
        )


def test_neq_type_mismatch_and_unlisted_event_field():
    # neq on type mismatch (bool True vs int 1) must be False per Rule Language §1.4
    assert eval_ast({"fact": "counterparty.is_new", "op": "neq", "value": 1}, {"type": "TRANSFER"}, {"counterparty.is_new": True}) is False
    assert eval_ast({"fact": "event.amount", "op": "neq", "value": 500}, {"type": "TRANSFER", "amount": 1000}, {}) is True
    assert eval_ast({"fact": "event.amount", "op": "neq", "value": 1000}, {"type": "TRANSFER", "amount": 1000}, {}) is False

    # Unlisted event.* field counts as missing even if present in JSON
    ev = {"type": "TRANSFER", "risk_score": 95}
    assert eval_ast({"fact": "event.risk_score", "op": "gte", "value": 80}, ev, {}) is False
    assert eval_ast({"fact": "event.risk_score", "op": "is_missing"}, ev, {}) is True

    # Unknown f.* metric counts as missing
    assert eval_ast({"fact": "f.__unknown__", "op": "gte", "value": 1}, ev, {}) is False
    assert eval_ast({"fact": "f.__unknown__", "op": "not_in", "value": ["x"]}, ev, {}) is False
    assert eval_ast({"not": {"fact": "f.__unknown__", "op": "not_in", "value": ["x"]}}, ev, {}) is True


@pytest.mark.asyncio
async def test_priority_tiebreak_disabled_and_stop(client):
    from tests.conftest import make_customer, make_session_start

    rules = [
        {
            "id": "R-B",
            "priority": 10,
            "enabled": True,
            "stop": True,
            "when": {"fact": "event.amount", "op": "gte", "value": 1000},
            "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False},
        },
        {
            "id": "R-A",
            "priority": 10,
            "enabled": True,
            "stop": True,
            "when": {"fact": "f.out_count_10m", "op": "gte", "value": 0},
            "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
        },
        {
            "id": "R-DISABLED",
            "priority": 1,
            "enabled": False,
            "stop": False,
            "when": {"fact": "f.failed_logins_45m", "op": "gte", "value": 0},
            "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": False},
        },
    ]
    r = await client.post("/decide", json=make_session_start(rules=rules))
    assert r.status_code == 200

    r2 = await client.post(
        "/decide",
        json={
            "session_id": "S-1",
            "seq": 2,
            "type": "TRANSFER",
            "ts": "2026-12-10T18:05:00+06:00",
            "received_at": "2026-12-10T18:05:00+06:00",
            "account_id": "A-1",
            "amount": 2000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "BD-DAC",
            "customer": make_customer(),
            "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
        },
    )
    assert r2.status_code == 200
    body = r2.json()
    # R-A beats R-B on code-point tie-break and stops before R-B
    assert body["decision"] == "DECLINE"
    assert body["matched_rules"] == ["R-A"]
    assert body["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    # Disabled rule's f.failed_logins_45m must NOT be echoed
    assert "f.out_count_10m" in body["facts"]
    assert "f.failed_logins_45m" not in body["facts"]


@pytest.mark.asyncio
async def test_reason_codes_only_from_winning_decision(client):
    from tests.conftest import make_customer, make_session_start

    rules = [
        {
            "id": "R-HOLD",
            "priority": 10,
            "enabled": True,
            "stop": False,
            "when": {"fact": "event.amount", "op": "gte", "value": 1000},
            "then": {"decision": "HOLD", "reason": "CARD_TESTING", "freeze": False},
        },
        {
            "id": "R-DECLINE",
            "priority": 20,
            "enabled": True,
            "stop": False,
            "when": {"fact": "event.amount", "op": "gte", "value": 1000},
            "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False},
        },
    ]
    assert (await client.post("/decide", json=make_session_start(rules=rules))).status_code == 200
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-1",
            "seq": 2,
            "type": "TRANSFER",
            "ts": "2026-12-10T18:05:00+06:00",
            "received_at": "2026-12-10T18:05:00+06:00",
            "account_id": "A-1",
            "amount": 2000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "BD-DAC",
            "customer": make_customer(),
            "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["decision"] == "DECLINE"
    assert body["matched_rules"] == ["R-HOLD", "R-DECLINE"]
    assert body["reason_codes"] == ["MULE_ACTIVITY"]


def test_outcome_words_pin_freeze_and_stop():
    from app.compiler import _apply_outcome_words

    when = {"all": []}
    out = _apply_outcome_words(
        "If x, decline it as mule activity and keep checking the rest.",
        (when, "DECLINE", "MULE_ACTIVITY", True, True),
    )
    assert out == (when, "DECLINE", "MULE_ACTIVITY", False, False)
    out = _apply_outcome_words(
        "Decline it as an account takeover, freeze the account, and don\u2019t check any further rules.",
        (when, "DECLINE", "ACCOUNT_TAKEOVER", False, False),
    )
    assert out == (when, "DECLINE", "ACCOUNT_TAKEOVER", True, True)
