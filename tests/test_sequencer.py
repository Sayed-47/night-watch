import asyncio
import pytest

from tests.conftest import make_customer, make_session_start


def _transfer(session_id, seq, amount=1000, ts="2026-12-10T18:01:00+06:00"):
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": ts,
        "account_id": "A-1",
        "amount": amount,
        "rail": "NPSB",
        "device_id": "D-1",
        "geo": "BD-DAC",
        "customer": make_customer(),
        "counterparty": {"account_id": "CP-1", "bank": "EBL", "name": "Test", "first_seen": None},
    }


@pytest.mark.asyncio
async def test_ooo_reverse_burst_and_idempotency(client):
    r = await client.post("/decide", json=make_session_start(accounts={"A-1": 50000}))
    assert r.status_code == 200

    async def send_delayed(delay, payload):
        await asyncio.sleep(delay)
        return await client.post("/decide", json=payload)

    # Send seq 5, 4, 3, 2 in reverse order
    r5, r4, r3, r2 = await asyncio.gather(
        send_delayed(0.00, _transfer("S-1", 5, amount=4000)),
        send_delayed(0.02, _transfer("S-1", 4, amount=3000)),
        send_delayed(0.04, _transfer("S-1", 3, amount=2000)),
        send_delayed(0.06, _transfer("S-1", 2, amount=1000)),
    )
    assert r2.json()["balance_after"] == 49000
    assert r3.json()["balance_after"] == 47000
    assert r4.json()["balance_after"] == 44000
    assert r5.json()["balance_after"] == 40000

    # Idempotent replay of seq=3
    r3_dup = await client.post("/decide", json=_transfer("S-1", 3, amount=2000))
    assert r3_dup.status_code == 200
    assert r3_dup.json() == r3.json()

    # Payload mismatch
    r3_bad = await client.post("/decide", json=_transfer("S-1", 3, amount=2001))
    assert r3_bad.status_code == 409
    assert r3_bad.json() == {"error": "PAYLOAD_MISMATCH"}


@pytest.mark.asyncio
async def test_gap_timeout_jumps_multiple_missing_and_stale_seq(client):
    r = await client.post(
        "/decide",
        json=make_session_start(hold_capacity_per_hour=5, gap_timeout_ms=120),
    )
    assert r.status_code == 200

    # Never send seq=2 or seq=3; send seq=4
    r4 = await client.post("/decide", json=_transfer("S-1", 4, amount=1000))
    assert r4.status_code == 200
    assert r4.json()["balance_after"] == 99000

    # Late seq=2 and seq=3 -> STALE_SEQ
    r2 = await client.post("/decide", json=_transfer("S-1", 2, amount=1000))
    assert r2.status_code == 409
    assert r2.json() == {"error": "STALE_SEQ"}

    r3 = await client.post("/decide", json=_transfer("S-1", 3, amount=1000))
    assert r3.status_code == 409
    assert r3.json() == {"error": "STALE_SEQ"}


@pytest.mark.asyncio
async def test_session_isolation(client):
    r1 = await client.post("/decide", json=make_session_start(session_id="S-A", accounts={"A-1": 10000}))
    r2 = await client.post("/decide", json=make_session_start(session_id="S-B", accounts={"A-1": 20000}))
    assert r1.status_code == 200 and r2.status_code == 200

    t1 = await client.post("/decide", json=_transfer("S-A", 2, amount=3000))
    t2 = await client.post("/decide", json=_transfer("S-B", 2, amount=5000))
    assert t1.json()["balance_after"] == 7000
    assert t2.json()["balance_after"] == 15000


@pytest.mark.asyncio
async def test_compilation_failed_idempotency_and_buffered_duplicate(client):
    # Start session with one valid pre-compiled rule
    r1 = await client.post(
        "/decide",
        json=make_session_start(
            session_id="S-422",
            rules=[
                {
                    "id": "R-1",
                    "priority": 10,
                    "enabled": True,
                    "stop": False,
                    "when": {"fact": "event.amount", "op": "gte", "value": 5000},
                    "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
                }
            ],
            gap_timeout_ms=200,
        ),
    )
    assert r1.status_code == 200

    # seq=2: RULES_UPDATE with invalid pre-compiled AST (freeze on HOLD) -> 422
    bad_update = {
        "session_id": "S-422",
        "seq": 2,
        "type": "RULES_UPDATE",
        "ts": "2026-12-10T18:01:00+06:00",
        "received_at": "2026-12-10T18:01:00+06:00",
        "rules": {
            "version": "R-BAD",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-BAD-1",
                    "priority": 1,
                    "enabled": True,
                    "stop": False,
                    "when": {"fact": "event.amount", "op": "gt", "value": 10},
                    "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
                }
            ],
        },
    }
    r2 = await client.post("/decide", json=bad_update)
    assert r2.status_code == 422
    assert r2.json() == {"error": "COMPILATION_FAILED"}

    # Duplicate seq=2 with identical payload -> cached 422
    r2_dup = await client.post("/decide", json=bad_update)
    assert r2_dup.status_code == 422
    assert r2_dup.json() == {"error": "COMPILATION_FAILED"}

    # Duplicate seq=2 with different payload -> 409 PAYLOAD_MISMATCH
    bad_update_mod = {**bad_update, "rules": {**bad_update["rules"], "version": "R-BAD-2"}}
    r2_mod = await client.post("/decide", json=bad_update_mod)
    assert r2_mod.status_code == 409
    assert r2_mod.json() == {"error": "PAYLOAD_MISMATCH"}

    # seq=3 & seq=4: Buffered duplicate of seq=4 while seq=3 is missing, then seq=3 arrives
    # Also verifies old ruleset R-1 is preserved after failed RULES_UPDATE (amount=5000 -> HOLD)
    ev4 = _transfer("S-422", 4, amount=5000)
    ev3 = _transfer("S-422", 3, amount=1000)

    async def send_ev4_twice():
        t_a = asyncio.create_task(client.post("/decide", json=ev4))
        await asyncio.sleep(0.02)
        t_b = asyncio.create_task(client.post("/decide", json=ev4))
        await asyncio.sleep(0.03)
        t_3 = asyncio.create_task(client.post("/decide", json=ev3))
        return await asyncio.gather(t_a, t_b, t_3)

    ra, rb, r3 = await send_ev4_twice()
    assert r3.status_code == 200 and r3.json()["decision"] == "APPROVE"
    assert ra.status_code == 200 and rb.status_code == 200
    assert ra.json() == rb.json()
    assert ra.json()["decision"] == "HOLD"
    assert ra.json()["balance_after"] == 94000

    # Duplicate delivery with a different received_at must return cached response (not 409)
    ev3_retry = {**ev3, "received_at": "2026-12-10T18:10:00+06:00"}
    r3_retry = await client.post("/decide", json=ev3_retry)
    assert r3_retry.status_code == 200
    assert r3_retry.json() == r3.json()
