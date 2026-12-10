import asyncio
import json
import os
from pathlib import Path
import pytest

from app.compiler import _RULE_CACHE


@pytest.mark.asyncio
async def test_night0_exact_replay(client):
    night0_path = Path(__file__).resolve().parent.parent / "spec_bundle" / "problem_set" / "Night_Watch_Night_0.json"
    data = json.loads(night0_path.read_text(encoding="utf-8"))
    deliveries = data["deliveries"]

    # Unless NIGHT_WATCH_LIVE_LLM=1 is set, seed _RULE_CACHE with the exact
    # Rule Language §1.7 ASTs for Night 0 so the full Night 0 pipeline runs deterministically.
    if os.environ.get("NIGHT_WATCH_LIVE_LLM") != "1":
        r_ato_02_ast = (
            {
                "all": [
                    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                    {"fact": "counterparty.is_new", "op": "eq", "value": True},
                    {
                        "any": [
                            {"fact": "event.amount", "op": "gte", "value": 50000},
                            {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                        ]
                    },
                ]
            },
            "DECLINE",
            "ACCOUNT_TAKEOVER",
            True,
            True,
        )
        r_ato_03_ast = (
            {
                "all": [
                    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                ]
            },
            "HOLD",
            "ACCOUNT_TAKEOVER",
            False,
            False,
        )
        _RULE_CACHE[deliveries[0]["event"]["config"]["rules"]["rules"][0]["text"]] = r_ato_02_ast
        _RULE_CACHE[deliveries[4]["event"]["rules"]["rules"][0]["text"]] = r_ato_02_ast
        _RULE_CACHE[deliveries[4]["event"]["rules"]["rules"][1]["text"]] = r_ato_03_ast

    # Deliveries 0, 1 sequentially
    for idx in (0, 1):
        d = deliveries[idx]
        resp = await client.post("/decide", json=d["event"])
        assert resp.status_code == d["status"]
        assert resp.json() == d["body"]

    # Deliveries 2 (seq=3) and 3 (seq=4) in OOO wave order [4, 3] with 50ms stagger
    d3_item = deliveries[2]  # seq 3
    d4_item = deliveries[3]  # seq 4

    async def send_staggered(delay, item):
        await asyncio.sleep(delay)
        return await client.post("/decide", json=item["event"])

    r4, r3 = await asyncio.gather(
        send_staggered(0.00, d4_item),
        send_staggered(0.05, d3_item),
    )
    assert r3.status_code == d3_item["status"] and r3.json() == d3_item["body"]
    assert r4.status_code == d4_item["status"] and r4.json() == d4_item["body"]

    # Deliveries 4, 5, 6 sequentially
    for idx in (4, 5, 6):
        d = deliveries[idx]
        resp = await client.post("/decide", json=d["event"])
        assert resp.status_code == d["status"]
        actual = resp.json()
        expected = d["body"]
        for key in ("decision", "reason_codes", "matched_rules", "actions"):
            assert actual[key] == expected[key]
        if "balance_after" in expected:
            assert actual["balance_after"] == expected["balance_after"]
        if "facts" in expected:
            assert actual["facts"] == expected["facts"]
