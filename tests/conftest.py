import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import SESSIONS, app


@pytest.fixture(autouse=True)
def clear_sessions():
    SESSIONS.clear()
    yield
    SESSIONS.clear()


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


def make_customer(cid="C-1", home_geo="BD-DAC", segment="SALARIED", age_band="26-35", avg_monthly_out=50000):
    return {
        "id": cid,
        "home_geo": home_geo,
        "segment": segment,
        "age_band": age_band,
        "account_age_days": 365,
        "last_active_days": 1,
        "avg_monthly_out": avg_monthly_out,
    }


def make_session_start(
    session_id="S-1",
    seq=1,
    accounts=None,
    rules=None,
    default=None,
    hold_capacity_per_hour=2,
    gap_timeout_ms=150,
    ts="2026-12-10T18:00:00+06:00",
):
    if accounts is None:
        acc_list = [
            {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
            {"account_id": "A-2", "customer_id": "C-2", "balance": 50000},
        ]
    elif isinstance(accounts, dict):
        acc_list = [
            {"account_id": k, "customer_id": f"C-{i}", "balance": v}
            for i, (k, v) in enumerate(accounts.items(), 1)
        ]
    else:
        acc_list = accounts

    return {
        "session_id": session_id,
        "seq": seq,
        "type": "SESSION_START",
        "ts": ts,
        "received_at": ts,
        "config": {
            "night_start": ts,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_capacity_per_hour,
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": acc_list,
            "rules": {
                "version": "R-1",
                "default": default if default is not None else {"decision": "APPROVE", "reason": "NONE"},
                "rules": rules if rules is not None else [],
            },
        },
    }
