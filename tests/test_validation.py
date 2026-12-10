import pytest

from tests.conftest import make_customer, make_session_start


@pytest.mark.asyncio
async def test_malformed_json(client):
    for raw in [b"not-json", b"[]", b'"hi"']:
        r = await client.post("/decide", content=raw, headers={"content-type": "application/json"})
        assert r.status_code == 400
        assert r.json() == {"error": "MALFORMED_JSON"}


@pytest.mark.asyncio
async def test_missing_and_invalid_fields(client):
    r = await client.post("/decide", json=make_session_start())
    assert r.status_code == 200

    # Missing seq
    ev = {
        "session_id": "S-1",
        "type": "TRANSFER",
        "ts": "2026-12-10T18:01:00+06:00",
        "received_at": "2026-12-10T18:01:00+06:00",
    }
    r = await client.post("/decide", json=ev)
    assert r.status_code == 400
    assert r.json() == {"error": "MISSING_FIELD"}

    # Unknown type
    ev["seq"] = 2
    ev["type"] = "WIRE_TRANSFER"
    r = await client.post("/decide", json=ev)
    assert r.status_code == 400
    assert r.json() == {"error": "UNKNOWN_TYPE"}

    # Invalid seq (bool is not int!)
    r = await client.post(
        "/decide",
        json={
            **ev,
            "type": "LOGIN",
            "seq": True,
            "device_id": "D-1",
            "geo": "Dhaka",
            "customer": make_customer(),
            "success": True,
        },
    )
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}

    # Invalid ts format / received_at < ts
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-1",
            "seq": 2,
            "type": "LOGIN",
            "ts": "2026-12-10T18:02:00+06:00",
            "received_at": "2026-12-10T18:01:00+06:00",
            "device_id": "D-1",
            "geo": "Dhaka",
            "customer": make_customer(),
            "success": True,
        },
    )
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}

    # Unknown session
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-UNKNOWN",
            "seq": 1,
            "type": "LOGIN",
            "ts": "2026-12-10T18:01:00+06:00",
            "received_at": "2026-12-10T18:01:00+06:00",
            "device_id": "D-1",
            "geo": "Dhaka",
            "customer": make_customer(),
            "success": True,
        },
    )
    assert r.status_code == 400
    assert r.json() == {"error": "UNKNOWN_SESSION"}

    # Invalid amount (bool, float, <=0, str)
    base_tr = {
        "session_id": "S-1",
        "seq": 2,
        "type": "TRANSFER",
        "ts": "2026-12-10T18:01:00+06:00",
        "received_at": "2026-12-10T18:01:00+06:00",
        "account_id": "A-1",
        "amount": 1000,
        "rail": "NPSB",
        "device_id": "D-1",
        "geo": "BD-DAC",
        "customer": make_customer(),
        "counterparty": {"account_id": "CP-1", "bank": "EBL", "name": "Test", "first_seen": None},
    }
    for bad_amt in [0, -100, 10.5, True, "100"]:
        r = await client.post("/decide", json={**base_tr, "amount": bad_amt})
        assert r.status_code == 400
        assert r.json() == {"error": "INVALID_FIELD"}

    # Unknown account
    r = await client.post("/decide", json={**base_tr, "account_id": "NOPE"})
    assert r.status_code == 400
    assert r.json() == {"error": "UNKNOWN_ACCOUNT"}

    # INTERNAL transfer with unknown counterparty account
    r = await client.post("/decide", json={**base_tr, "rail": "INTERNAL"})
    assert r.status_code == 400
    assert r.json() == {"error": "UNKNOWN_ACCOUNT"}

    # State invariance: valid seq=2 still succeeds after all those 400s!
    r = await client.post("/decide", json={**base_tr, "memo": None, "extra_ignored": 123})
    assert r.status_code == 200
    assert r.json()["decision"] == "APPROVE"
    assert r.json()["balance_after"] == 99000


@pytest.mark.asyncio
async def test_nested_block_and_session_config_validation(client):
    # Missing night_start -> 400 MISSING_FIELD
    bad_start = make_session_start(session_id="S-BAD-1")
    del bad_start["config"]["night_start"]
    r = await client.post("/decide", json=bad_start)
    assert r.status_code == 400
    assert r.json() == {"error": "MISSING_FIELD"}

    # Invalid night_end timestamp -> 400 INVALID_FIELD
    bad_start2 = make_session_start(session_id="S-BAD-2")
    bad_start2["config"]["night_end"] = "2026-12-11T04:00:00Z"
    r = await client.post("/decide", json=bad_start2)
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}

    # Missing customer_id in accounts -> 400 MISSING_FIELD
    bad_start3 = make_session_start(session_id="S-BAD-3")
    del bad_start3["config"]["accounts"][0]["customer_id"]
    r = await client.post("/decide", json=bad_start3)
    assert r.status_code == 400
    assert r.json() == {"error": "MISSING_FIELD"}

    # Valid session start for event-level checks
    r = await client.post("/decide", json=make_session_start(session_id="S-V2"))
    assert r.status_code == 200

    # CARD_TXN with non-string merchant.category -> 400 INVALID_FIELD
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-V2",
            "seq": 2,
            "type": "CARD_TXN",
            "ts": "2026-12-10T18:01:00+06:00",
            "received_at": "2026-12-10T18:01:00+06:00",
            "account_id": "A-1",
            "amount": 500,
            "card_id": "CARD-1",
            "merchant": {"id": "M-1", "category": 123, "country": "BD"},
            "entry_mode": "POS",
            "customer": make_customer(),
        },
    )
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}

    # BENEFICIARY_ADD with non-string beneficiary.bank -> 400 INVALID_FIELD
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-V2",
            "seq": 2,
            "type": "BENEFICIARY_ADD",
            "ts": "2026-12-10T18:01:00+06:00",
            "received_at": "2026-12-10T18:01:00+06:00",
            "customer": make_customer(),
            "beneficiary": {"account_id": "X-1", "bank": 999, "name": "Bob"},
        },
    )
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}

    # Unlisted memo on LOGIN is ignored (200), whereas non-string memo on TRANSFER -> 400 INVALID_FIELD
    r = await client.post(
        "/decide",
        json={
            "session_id": "S-V2",
            "seq": 2,
            "type": "LOGIN",
            "ts": "2026-12-10T18:01:00+06:00",
            "received_at": "2026-12-10T18:01:00+06:00",
            "device_id": "D-1",
            "geo": "BD-DAC",
            "customer": make_customer(),
            "success": True,
            "memo": 12345,
        },
    )
    assert r.status_code == 200
