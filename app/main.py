from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.compiler import CompilationError, compile_ruleset
from app.evaluator import evaluate_event
from app.models import DefaultOutcome, SessionConfig
from app.session import Session
from app.validator import ValidationError, parse_and_validate

app = FastAPI(title="Night Watch Fraud Engine")

SESSIONS: dict[str, Session] = {}


def _parse_default(raw_default: Any) -> DefaultOutcome:
    if type(raw_default) is dict:
        return DefaultOutcome(
            decision=raw_default.get("decision", "APPROVE"),
            reason=raw_default.get("reason", "NONE"),
        )
    return DefaultOutcome()


def _parse_accounts(raw_accounts: Any) -> dict[str, int]:
    if type(raw_accounts) is list:
        return {item["account_id"]: item["balance"] for item in raw_accounts}
    if type(raw_accounts) is dict:
        return dict(raw_accounts)
    return {}


async def process_event(
    session: Session,
    event: dict[str, Any],
    ts_dt: datetime,
    recv_dt: datetime,
) -> tuple[int, dict[str, Any]]:
    ev_type = event["type"]

    if ev_type == "SESSION_START":
        cfg = event["config"]
        session.ledger.init_accounts(_parse_accounts(cfg["accounts"]))
        session.config = SessionConfig(
            hold_capacity_per_hour=cfg["hold_capacity_per_hour"],
            gap_timeout_ms=cfg["gap_timeout_ms"],
        )
        ruleset = cfg["rules"]
        session.default = _parse_default(ruleset.get("default"))
        raw_rules = ruleset.get("rules", [])
        try:
            session.rules = await compile_ruleset(raw_rules)
        except CompilationError:
            session.rules = []
            session.ledger.record_event(event, ts_dt)
            return 422, {"error": "COMPILATION_FAILED"}

        session.ledger.record_event(event, ts_dt)
        return 200, {
            "decision": "ACK",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
        }

    if ev_type == "RULES_UPDATE":
        ruleset = event["rules"]
        raw_rules = ruleset.get("rules", [])
        try:
            compiled = await compile_ruleset(raw_rules)
        except CompilationError:
            session.ledger.record_event(event, ts_dt)
            return 422, {"error": "COMPILATION_FAILED"}

        session.rules = compiled
        if "default" in ruleset and ruleset["default"] is not None:
            session.default = _parse_default(ruleset["default"])
        session.ledger.record_event(event, ts_dt)
        return 200, {
            "decision": "ACK",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
        }

    body = evaluate_event(session, event, ts_dt)
    return 200, body


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=500, content={"error": "INTERNAL_ERROR"})


@app.get("/")
async def root() -> dict[str, str]:
    return {"status": "ok", "service": "night-watch"}


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    raw_body = await request.body()
    try:
        event, ts_dt, recv_dt = parse_and_validate(raw_body, SESSIONS)
    except ValidationError as exc:
        return JSONResponse(status_code=400, content={"error": exc.code})
    except Exception:
        return JSONResponse(status_code=400, content={"error": "INVALID_FIELD"})

    session_id = event["session_id"]
    session = SESSIONS.get(session_id)
    if session is None:
        session = Session(session_id)
        SESSIONS[session_id] = session

    status, body = await session.submit_event(event, ts_dt, recv_dt, process_event)
    return JSONResponse(status_code=status, content=body)
