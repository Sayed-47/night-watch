import asyncio
import pytest

from tests.conftest import make_customer, make_session_start


def _transfer(seq, amount=10000, rail="NPSB", cp_acc="CP-1", ts="2026-12-10T23:10:00+06:00"):
    return {
        "session_id": "S-1",
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": ts,
        "account_id": "A-1",
        "amount": amount,
        "rail": rail,
        "device_id": "D-1",
        "geo": "BD-DAC",
        "customer": make_customer(),
        "counterparty": {"account_id": cp_acc, "bank": "EBL", "name": "Test", "first_seen": None},
    }


@pytest.mark.asyncio
async def test_concurrency_rush_hour(client):
    r = await client.post("/decide", json=make_session_start(accounts={"A-1": 100000}))
    assert r.status_code == 200

    resps = await asyncio.gather(*[client.post("/decide", json=_transfer(seq)) for seq in range(2, 32)])
    for idx, resp in enumerate(resps):
        seq = idx + 2
        data = resp.json()
        if seq <= 11:
            assert data["decision"] == "APPROVE"
            assert data["balance_after"] == 100000 - (seq - 1) * 10000
        else:
            assert data["decision"] == "DECLINE"
            assert data["reason_codes"] == ["INSUFFICIENT_FUNDS"]
            assert data["balance_after"] == 0


@pytest.mark.asyncio
async def test_hold_capacity_internal_verdict_and_freeze(client):
    rules = [
        {
            "id": "R-HOLD",
            "priority": 10,
            "enabled": True,
            "stop": False,
            "when": {"fact": "event.amount", "op": "eq", "value": 5000},
            "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
        },
        {
            "id": "R-FREEZE",
            "priority": 5,
            "enabled": True,
            "stop": True,
            "when": {"fact": "event.amount", "op": "eq", "value": 9999},
            "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": True},
        },
    ]
    r = await client.post(
        "/decide",
        json=make_session_start(
            accounts={"A-1": 50000, "A-2": 10000},
            rules=rules,
            hold_capacity_per_hour=2,
            gap_timeout_ms=150,
        ),
    )
    assert r.status_code == 200

    # seq=2: INTERNAL transfer HELD (A-1: 45000, A-2 still 10000)
    r2 = await client.post("/decide", json=_transfer(2, amount=5000, rail="INTERNAL", cp_acc="A-2", ts="2026-12-10T23:10:00+06:00"))
    assert r2.json()["decision"] == "HOLD"
    assert r2.json()["balance_after"] == 45000

    # seq=3: another HOLD in same hour -> succeeds
    r3 = await client.post("/decide", json=_transfer(3, amount=5000, ts="2026-12-10T23:20:00+06:00"))
    assert r3.json()["decision"] == "HOLD"

    # seq=4: 3rd HOLD in same hour -> HOLD_CAPACITY_EXCEEDED -> APPROVE
    r4 = await client.post("/decide", json=_transfer(4, amount=5000, ts="2026-12-10T23:30:00+06:00"))
    assert r4.json()["decision"] == "APPROVE"
    assert r4.json()["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert r4.json()["matched_rules"] == ["R-HOLD"]

    # seq=5: Resolve seq=2 as LEGIT -> credits A-2 (10000 -> 15000)
    r5 = await client.post(
        "/decide",
        json={
            "session_id": "S-1",
            "seq": 5,
            "type": "ANALYST_VERDICT",
            "ts": "2026-12-10T23:35:00+06:00",
            "received_at": "2026-12-10T23:35:00+06:00",
            "ref_seq": 2,
            "verdict": "LEGIT",
        },
    )
    assert r5.json()["decision"] == "ACK"

    # seq=6: Resolve seq=3 as FRAUD -> refunds A-1 (+5000)
    r6 = await client.post(
        "/decide",
        json={
            "session_id": "S-1",
            "seq": 6,
            "type": "ANALYST_VERDICT",
            "ts": "2026-12-10T23:36:00+06:00",
            "received_at": "2026-12-10T23:36:00+06:00",
            "ref_seq": 3,
            "verdict": "FRAUD",
        },
    )
    assert r6.json()["decision"] == "ACK"

    # seq=7: Freeze A-1
    r7 = await client.post("/decide", json=_transfer(7, amount=9999, ts="2026-12-10T23:40:00+06:00"))
    assert r7.json()["decision"] == "DECLINE"
    assert r7.json()["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]

    # seq=8: Money-out on frozen account -> ACCOUNT_FROZEN
    r8 = await client.post("/decide", json=_transfer(8, amount=100, ts="2026-12-10T23:41:00+06:00"))
    assert r8.json()["decision"] == "DECLINE"
    assert r8.json()["reason_codes"] == ["ACCOUNT_FROZEN"]

    # seq=9: SALARY_CREDIT on frozen account -> APPROVE & credits!
    r9 = await client.post(
        "/decide",
        json={
            "session_id": "S-1",
            "seq": 9,
            "type": "SALARY_CREDIT",
            "ts": "2026-12-10T23:42:00+06:00",
            "received_at": "2026-12-10T23:42:00+06:00",
            "customer": make_customer(),
            "account_id": "A-1",
            "amount": 10000,
            "source": "ACME Corp",
        },
    )
    assert r9.json()["decision"] == "APPROVE"
    assert r9.json()["balance_after"] == 50000
