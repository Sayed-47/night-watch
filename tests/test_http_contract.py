import time

import pytest

from tests.conftest import make_customer, make_session_start


@pytest.mark.asyncio
async def test_root_and_health(client):
    r = await client.get("/")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "service": "night-watch"}
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [b"{bad", b"[1,2]", b"", b"null", b'"x"'])
async def test_malformed_bodies(client, body):
    r = await client.post("/decide", content=body)
    assert r.status_code == 400
    assert r.json() == {"error": "MALFORMED_JSON"}


@pytest.mark.asyncio
async def test_empty_ruleset_uses_default_and_is_fast(client):
    r = await client.post("/decide", json=make_session_start(accounts={"A-1": 10_000_000}))
    assert r.status_code == 200
    n = 300
    start = time.perf_counter()
    for i in range(n):
        ev = {
            "session_id": "S-1", "seq": i + 2, "type": "BILL_PAY",
            "ts": f"2026-12-10T18:{(i + 1) // 60:02d}:{(i + 1) % 60:02d}+06:00",
            "received_at": f"2026-12-10T18:{(i + 1) // 60:02d}:{(i + 1) % 60:02d}+06:00",
            "customer": make_customer(), "account_id": "A-1", "amount": 100,
            "biller_category": "ELECTRICITY",
        }
        r = await client.post("/decide", json=ev)
        assert r.status_code == 200
        body = r.json()
        assert body["decision"] == "APPROVE" and body["reason_codes"] == ["NONE"]
        assert body["matched_rules"] == [] and body["actions"] == []
        assert body["balance_after"] == 10_000_000 - 100 * (i + 1)
    per_req_ms = (time.perf_counter() - start) * 1000 / n
    print(f"avg /decide latency: {per_req_ms:.2f} ms")
    assert per_req_ms < 50


@pytest.mark.asyncio
async def test_unhashable_enum_value_is_invalid_field(client):
    await client.post("/decide", json=make_session_start())
    ev = {
        "session_id": "S-1", "seq": 2, "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T18:01:00+06:00", "received_at": "2026-12-10T18:01:00+06:00",
        "ref_seq": 1, "verdict": ["FRAUD"],
    }
    r = await client.post("/decide", json=ev)
    assert r.status_code == 400 and r.json() == {"error": "INVALID_FIELD"}
    ev["verdict"] = "FRAUD"
    r = await client.post("/decide", json=ev)
    assert r.status_code == 200


def test_type_mismatched_rule_value_compiles_and_is_false():
    from app.compiler import validate_compiled_payload
    from app.evaluator import eval_ast

    when, *_ = validate_compiled_payload({
        "when": {"fact": "event.amount", "op": "gt", "value": "7000"},
        "then": {"decision": "HOLD", "reason": "NONE", "freeze": True},
        "stop": False,
    })
    assert _[2] is False
    assert eval_ast(when, {"amount": 9000}, {}) is False
    assert eval_ast({"not": when}, {"amount": 9000}, {}) is True
