import pytest

from tests.conftest import make_customer, make_session_start


@pytest.mark.asyncio
async def test_builtin_facts_and_window_boundaries(client):
    rules = [
        {
            "id": "R-TEST",
            "priority": 10,
            "enabled": True,
            "stop": False,
            "when": {
                "all": [
                    {"fact": "counterparty.is_new", "op": "eq", "value": True},
                    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                    {"fact": "f.out_count_10m", "op": "gte", "value": 0},
                    {"fact": "f.out_sum_30m_inc", "op": "gte", "value": 1000},
                    {"fact": "f.card_cnt_5m", "op": "is_missing"},
                    {"fact": "txn.amount_pct_of_monthly_avg", "op": "gte", "value": 0},
                ]
            },
            "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
        }
    ]
    r = await client.post(
        "/decide",
        json=make_session_start(accounts={"A-1": 100000}, rules=rules),
    )
    assert r.status_code == 200

    # seq=2: SIM_SWAP at 18:00:00
    await client.post(
        "/decide",
        json={
            "session_id": "S-1",
            "seq": 2,
            "type": "SIM_SWAP",
            "ts": "2026-12-10T18:00:00+06:00",
            "received_at": "2026-12-10T18:00:00+06:00",
            "customer": make_customer(),
        },
    )

    # seq=3, 4: 2 failed LOGINs at 18:05:00 and 18:10:00
    for s, ts in [(3, "2026-12-10T18:05:00+06:00"), (4, "2026-12-10T18:10:00+06:00")]:
        await client.post(
            "/decide",
            json={
                "session_id": "S-1",
                "seq": s,
                "type": "LOGIN",
                "ts": ts,
                "received_at": ts,
                "device_id": "D-1",
                "geo": "Dhaka",
                "customer": make_customer(avg_monthly_out=0),
                "success": False,
            },
        )

    # seq=5: TRANSFER at 18:15:59 (15m59s after sim swap -> floor=15 mins)
    r5 = await client.post(
        "/decide",
        json={
            "session_id": "S-1",
            "seq": 5,
            "type": "TRANSFER",
            "ts": "2026-12-10T18:15:59+06:00",
            "received_at": "2026-12-10T18:15:59+06:00",
            "account_id": "A-1",
            "amount": 35000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "BD-DAC",
            "customer": make_customer(avg_monthly_out=0),
            "counterparty": {"account_id": "CP-NEW", "bank": "EBL", "name": "New", "first_seen": None},
        },
    )
    data = r5.json()
    assert data["decision"] == "HOLD"
    assert data["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert data["matched_rules"] == ["R-TEST"]
    assert data["balance_after"] == 65000
    assert data["facts"]["f.mins_since_sim_swap"] == 15
    assert data["facts"]["counterparty.is_new"] is True
    assert data["facts"]["f.out_count_10m"] == 0
    assert data["facts"]["f.failed_logins_45m"] == 2
    assert data["facts"]["f.out_sum_30m_inc"] == 35000
    assert data["facts"]["f.card_cnt_5m"] is None  # missing key on TRANSFER!
    assert data["facts"]["txn.amount_pct_of_monthly_avg"] == 3500000
