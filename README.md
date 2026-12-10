# Night Watch — Real-Time Stateful Fraud-Rule Engine

> **BYTECITY AI Hackathon · RUET CSE Fest 2K27 (Mission 01: Online Preliminary)**  
> Deterministic, stateful, real-time fraud-rule engine with natural-language rule compilation to a strict-typed AST.

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Uvicorn](https://img.shields.io/badge/Uvicorn-1%20Async%20Worker-2C3E50)](https://www.uvicorn.org/)
[![Tests](https://img.shields.io/badge/Tests-24%20Passed-2EA44F)](#testing)

---

## Overview

**Night Watch** processes concurrent, potentially out-of-order banking events (`TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY`, `LOGIN`, `SIM_SWAP`, `DEVICE_CHANGE`, `PASSWORD_RESET`, `BENEFICIARY_ADD`, `ANALYST_VERDICT`, etc.) across isolated `session_id`s, compiles English fraud rules into an exact JSON AST, and returns deterministic decisions (`APPROVE`, `HOLD`, `DECLINE`, `ACK`) with exact balances, `matched_rules`, `reason_codes`, `actions`, and computed `facts`.

### Why Single-Worker In-Memory `asyncio`?
- **Zero-race concurrency:** A single Uvicorn worker (`--workers 1`) with per-session `asyncio.Lock` serializes rush-hour bursts on the same account in sub-millisecond memory without distributed DB/Redis lock overhead.
- **Exact Python semantics:** Native arbitrary-precision integers (supports `> 32-bit` Taka amounts), `unicodedata.normalize("NFC", ...)` for Bangla/Banglish text, `ZoneInfo("Asia/Dhaka")` calendar math, and `asyncio.Future` buffering for out-of-order (`ooo`) events.

---

## Live Deployments

| | Base URL | Check |
| :--- | :--- | :--- |
| **Primary (Vultr)** | `https://night-watch.139.180.217.159.nip.io` | `GET /health` -> `200 {"status":"ok"}` |
| **Backup (Azure Container Apps)** | `https://night-watch.wonderfulfield-f0561898.southeastasia.azurecontainerapps.io` | `GET /health` -> `200 {"status":"ok"}` |

The grader appends `/health` and `/decide` to the base URL automatically.

---

## System Architecture

```mermaid
flowchart LR
    Client["Client / Grader"] --> Req["API Layer<br/>POST /decide"]
    Req --> Val["7-Stage Validator<br/>(400 before state mutation)"]
    Val --> Seq["Per-Session Sequencer<br/>(OOO Buffer + Gap Timer + Idempotency)"]
    Seq -->|SESSION_START / RULES_UPDATE| Comp["Parallel LLM Compiler<br/>(Cache + AST Validator + 6.8s Budget)"]
    Seq -->|In-Order Event| Pipe["Evaluation Pipeline"]
    Comp --> Pipe
    Pipe --> Frozen["1. Frozen Check"]
    Frozen --> Funds["2. Funds Check"]
    Funds --> Feat["3. 8 Built-in Facts + 49 f.* Features"]
    Feat --> AST["4. Strict AST Evaluator<br/>(DECLINE > HOLD > APPROVE)"]
    AST --> Cap["5. Dhaka-Hour Hold Capacity & Freeze"]
    Cap --> Ledger["6. Ledger Commit & History"]
    Ledger --> Resp["Decision Response<br/>(stored per seq for idempotent replay)"]
```

---

## Core Engineering Highlights

| Component | Module | Key Guarantees |
| :--- | :--- | :--- |
| **Strict Validation** | `app/validator.py` | Runs before touching sequencer state (`400` never consumes `seq` or mutates state). Enforces `type(x) is int` (`bool` rejected), `+06:00` timestamps with `received_at >= ts`, nullable `counterparty.first_seen`, and ignores unlisted fields. |
| **OOO Sequencer & Idempotency** | `app/session.py` | Buffers future `seq > next_seq` with `asyncio.Future`; non-resetting `gap_timeout_ms` jumps `next_seq = min(buffer.keys())` in one shot. Type-strict canonical payload comparison (`True != 1`, ignoring `received_at` on retries) handles `409 STALE_SEQ` and `409 PAYLOAD_MISMATCH`. |
| **Ledger & Holds** | `app/ledger.py` | `MONEY_IN` (`SALARY_CREDIT`, `REMITTANCE_IN`) credits even frozen accounts. `INTERNAL` holds reserve sender balance immediately and credit receiver only on `ANALYST_VERDICT: LEGIT`. `FRAUD` verdicts refund open holds and mark `counterparty.confirmed_fraud`. |
| **Facts & Features** | `app/features.py` | Declarative `FeatureSpec` registry covering all 8 built-in facts and 49 `f.*` time-windowed features (`[t - W, t]` inclusive, `include_current` on the 6 specified features, `None` vs `0` empty semantics, type-strict `distinct`). |
| **Rule Engine** | `app/evaluator.py` | Sorts enabled rules by `(priority, id)`. Strict typing on all operators (`neq`/`not_in` return `False` on missing/mismatched types; `not` flips `False` to `True`). `reason_codes` includes only reasons from rules matching the winning decision (`DECLINE > HOLD > APPROVE`). |
| **LLM Rule Compiler** | `app/compiler.py` | Compiles uncached enabled rules concurrently via `asyncio.gather` with persistent HTTP keep-alive, strict AST & enum validation, 1-retry error feedback, and a `6.8s` total budget (`422 COMPILATION_FAILED` preserves prior ruleset on `RULES_UPDATE`). |

---

## Project Structure

```text
night-watch/
├── app/
│   ├── main.py          # FastAPI app (GET /, GET /health, POST /decide)
│   ├── models.py        # Event types, enums, whitelisted facts, dataclasses
│   ├── validator.py     # 7-stage request validation (400 error codes)
│   ├── session.py       # Per-session lock, OOO sequencer, gap timer, idempotency
│   ├── ledger.py        # Balances, open holds, hourly capacity, freezes, verdicts
│   ├── features.py      # 8 built-in facts + 49 declarative f.* features
│   ├── compiler.py      # Parallel LLM English -> AST compiler + cache + validator
│   └── evaluator.py     # Strict AST evaluation & 6-step decision pipeline
├── tests/
│   ├── conftest.py
│   ├── test_night0.py       # Exact Night_Watch_Night_0.json replay (incl. OOO [4,3])
│   ├── test_validation.py   # 400 error paths & state invariance
│   ├── test_sequencer.py    # OOO waves, gap timeout, STALE_SEQ, 422 idempotency
│   ├── test_ledger.py       # 30-req concurrency rush, holds, INTERNAL, freezes
│   ├── test_http_contract.py # GET /, GET /health, malformed bodies, latency benchmark
│   ├── test_features.py     # Built-in facts & window boundaries
│   └── test_compiler.py     # Strict typing, Bangla NFC/NFD, tie-breaks, winning reasons
├── problem_set/             # Official problem statement, rule language & Night 0 fixture
├── Dockerfile
├── .dockerignore
├── requirements.txt
└── README.md
```

---

## Quick Start

### Local Setup

```bash
pip install -r requirements.txt

# Configure LLM provider (OpenAI and/or Gemini)
export OPENAI_API_KEY="sk-..."
# Optional:
# export GEMINI_API_KEY="..."
# export NIGHT_WATCH_OPENAI_MODEL="gpt-4.1-mini"

uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

### Docker

```bash
docker build -t night-watch .
docker run -d --name night-watch --restart unless-stopped \
  -p 8000:8000 \
  -e OPENAI_API_KEY="sk-..." \
  night-watch
```

---

## API Reference

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/` | `GET` | Service banner — returns `200 {"status": "ok", "service": "night-watch"}`. |
| `/health` | `GET` | Health check — returns `200 {"status": "ok"}`. |
| `/decide` | `POST` | Validates, sequences, and evaluates a single Night Watch event. |

```bash
BASE=https://night-watch.139.180.217.159.nip.io

curl $BASE/
# {"status":"ok","service":"night-watch"}

curl $BASE/health
# {"status":"ok"}

curl -X POST $BASE/decide -H 'Content-Type: application/json' -d '{
  "session_id": "S-014", "seq": 2, "type": "SIM_SWAP",
  "ts": "2026-12-10T23:00:00+06:00", "received_at": "2026-12-10T23:00:01+06:00",
  "customer": {"id": "C-113", "segment": "SALARIED", "age_band": "26-35",
               "account_age_days": 1460, "last_active_days": 1,
               "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
}'
# {"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}
```

Money-out events answer with the full decision body:

```json
{
  "decision": "DECLINE",
  "reason_codes": ["ACCOUNT_TAKEOVER"],
  "matched_rules": ["R-ATO-02"],
  "actions": [{"type": "FREEZE", "account_id": "A-113"}],
  "balance_after": 120000,
  "facts": {"f.mins_since_sim_swap": 20, "counterparty.is_new": true, "f.out_count_10m": 0},
  "explanation": "Decision DECLINE for TRANSFER seq=6."
}
```

**Error Responses:**
- `400`: `MALFORMED_JSON`, `MISSING_FIELD`, `UNKNOWN_TYPE`, `INVALID_FIELD`, `UNKNOWN_SESSION`, `UNKNOWN_ACCOUNT`
- `409`: `STALE_SEQ`, `PAYLOAD_MISMATCH`
- `422`: `COMPILATION_FAILED`

---

## Testing

```bash
pytest -v
```

Covers **24 automated tests** across all 9 grading dimensions (validation, OOO & gap-timeout sequencing, idempotency, 30-request concurrency rush, ledger/holds/verdicts/freezes, time-windowed features, strict AST & Bangla Unicode evaluation, multi-session isolation, and exact `Night_Watch_Night_0.json` replay).

---

## AI Coding Assistants & LLM APIs Used

- **AI Coding Assistants:** Antigravity (Google DeepMind), Kiro CLI
- **LLM APIs:** OpenAI (`gpt-4.1-mini` primary structured JSON rule compilation), Google Gemini (`gemini-2.5-flash` supported)
