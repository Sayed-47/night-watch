<div align="center">

# 🌙 Night Watch

### Real-time, stateful fraud-rule engine that compiles spoken English into exact rules

**BYTE CITY AI Hackathon · RUET CSE Fest 2K27 · Mission 01 (Online Preliminary)**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Tests](https://img.shields.io/badge/tests-27%20passing-2EA44F)](#-testing)
[![Night 0](https://img.shields.io/badge/Night%200-exact%20replay-2EA44F)](#-testing)
[![Latency](https://img.shields.io/badge/%2Fdecide-%3C1%20ms%20in--process-blueviolet)](#-testing)
[![Deploy](https://img.shields.io/badge/deployed-Vultr%20%2B%20Azure-0078D4)](#-live-deployments)

[Live Deployments](#-live-deployments) · [Architecture](#-system-architecture) · [API](#-api-reference) · [Run It](#-run-it) · [Testing](#-testing)

</div>

---

## 🎯 What It Does

It is 10 PM in Byte City and a fraud crew is attacking the bank. The risk desk rewrites its fraud rules **in plain English, mid-night**. Night Watch is the engine that enforces them.

For every event of a simulated banking night, Night Watch:

1. **Orders it** – events arrive late, twice, out of order, or never; each night is put back in `seq` order.
2. **Keeps the bank's state** – balances, reserved holds, freezes, analyst verdicts and the full history, isolated per `session_id`.
3. **Compiles the live ruleset** – each rule arrives as one English sentence and becomes an exact, strictly typed condition tree.
4. **Answers synchronously** – one deterministic decision (`APPROVE`, `HOLD`, `DECLINE`, `ACK`) with reason codes, matched rules, actions, balance and the facts the rules read.

---

## 🚀 Live Deployments

| | Base URL | Health |
| :--- | :--- | :--- |
| **Primary** · Vultr | `https://night-watch.139.180.217.159.nip.io` | `GET /health` → `200 {"status":"ok"}` |
| **Backup** · Azure Container Apps | `https://night-watch.wonderfulfield-f0561898.southeastasia.azurecontainerapps.io` | `GET /health` → `200 {"status":"ok"}` |

> The grader appends `/health` and `/decide` to the base URL automatically.

---

## 🏗 System Architecture

```mermaid
flowchart LR
    G(["Client / Grader"]) --> API["API Layer<br/>GET / · GET /health · POST /decide"]
    API --> V["Validator<br/>400 before any state change"]
    V --> S["Per-Session Sequencer<br/>out-of-order buffer · gap timer · idempotent replay"]
    S -->|"SESSION_START / RULES_UPDATE"| C["Rule Compiler<br/>English → condition tree<br/>cache · schema check · time budget"]
    S -->|"event in seq order"| P
    C --> P

    subgraph P ["Decision Pipeline"]
        direction TB
        P1["1 · Money in → credit"] --> P2["2 · Frozen account"]
        P2 --> P3["3 · Funds"]
        P3 --> P4["4 · Facts & features + rule evaluator<br/>DECLINE > HOLD > APPROVE"]
        P4 --> P5["5 · Hourly hold capacity"]
        P5 --> P6["6 · Freeze"]
        P6 --> P7["7 · Apply to ledger & store"]
    end

    P --> R(["Decision Response"])
```

### Key design decisions

| Goal | Decision |
| :--- | :--- |
| **Never lose money in a rush** | One async worker and one lock per session serialise every event of a night. A 30-request burst on one account cannot double-spend, and there is no distributed lock to get wrong. |
| **Determinism** | Rules are compiled **once** per ruleset, then evaluated by plain code. The model is never in the decision path of a money event. `freeze` and `stop` are pinned to the spec's fixed outcome words rather than left to the model. |
| **Exact semantics** | Strict JSON typing (`true` is not `1`), false-on-missing for every operator except `is_missing`, NFC + lower-casing for Bangla memos, arbitrary-precision integers, Dhaka-clock hours. |
| **Messy delivery** | Future `seq`s wait in a buffer; when `gap_timeout_ms` passes, the night moves on and late copies get `409 STALE_SEQ`. Duplicates replay the stored response exactly, ignoring `received_at`. |
| **Speed** | In-memory state, no database round trip: under 1 ms per `/decide` in process. |
| **Isolation** | Every `session_id` owns its own ledger, history, ruleset and sequencer. |

### Module map

| Module | Responsibility |
| :--- | :--- |
| `app/main.py` | Thin FastAPI entrypoint: routes, session registry, ruleset lifecycle. |
| `app/validator.py` | Request validation → `MALFORMED_JSON`, `MISSING_FIELD`, `INVALID_FIELD`, `UNKNOWN_TYPE`, `UNKNOWN_SESSION`, `UNKNOWN_ACCOUNT`. Runs before state is touched. |
| `app/session.py` | Sequencer: ordering, gap timeout, duplicate replay, `STALE_SEQ`, `PAYLOAD_MISMATCH`. |
| `app/compiler.py` | English → condition tree with OpenAI `gpt-4.1` (Gemini fallback), text cache, schema validation, one retry with error feedback, 6.8 s budget, `422` on failure. |
| `app/features.py` | The 8 built-in facts and all 49 `f.*` features of the keyword table as one declarative registry. |
| `app/evaluator.py` | Condition evaluation and the seven-step decision pipeline. |
| `app/ledger.py` | Balances, open holds, hourly capacity, freezes, verdicts, history. |
| `app/models.py` | Enums, keyword whitelist, dataclasses. |

---

## 📁 Repository Structure

```text
night-watch/
├── app/                        # The service
│   ├── main.py                 #   API layer
│   ├── validator.py            #   request validation
│   ├── session.py              #   per-session sequencer
│   ├── compiler.py             #   English → rule compiler
│   ├── features.py             #   facts & features
│   ├── evaluator.py            #   rule evaluator + decision pipeline
│   ├── ledger.py               #   money state
│   └── models.py               #   enums & dataclasses
├── tests/                      # 27 tests
│   ├── test_night0.py          #   exact replay of the official practice night
│   ├── test_http_contract.py   #   GET /, GET /health, malformed bodies, latency
│   ├── test_validation.py      #   400 paths, state untouched
│   ├── test_sequencer.py       #   out-of-order, gap timeout, 409s, 422 replay
│   ├── test_ledger.py          #   30-request rush, holds, internal transfers, freezes
│   ├── test_features.py        #   built-in facts, window boundaries
│   └── test_compiler.py        #   strict typing, Bangla, tie-breaks, outcome words
├── problem_set/                # Official statement, rule language, Night 0
├── Dockerfile
├── .dockerignore
├── requirements.txt
└── pytest.ini
```

---

## 📡 API Reference

| Method | Path | Response |
| :--- | :--- | :--- |
| `GET` | `/` | `200 {"status":"ok","service":"night-watch"}` |
| `GET` | `/health` | `200 {"status":"ok"}` |
| `POST` | `/decide` | One event in, one decision out |

```bash
BASE=https://night-watch.139.180.217.159.nip.io

curl $BASE/
# {"status":"ok","service":"night-watch"}

curl $BASE/health
# {"status":"ok"}
```

### `POST /decide`

<details open>
<summary><b>Money-out event</b> → full decision</summary>

```bash
curl -X POST $BASE/decide -H 'Content-Type: application/json' -d '{
  "session_id": "S-014", "seq": 6, "type": "TRANSFER",
  "ts": "2026-12-10T23:20:00+06:00", "received_at": "2026-12-10T23:20:03+06:00",
  "customer": {"id": "C-113", "segment": "SALARIED", "age_band": "26-35",
               "account_age_days": 1460, "last_active_days": 1,
               "avg_monthly_out": 30000, "home_geo": "Rajshahi"},
  "account_id": "A-113", "amount": 15000, "rail": "NPSB",
  "device_id": "D-ff02", "geo": "Dhaka",
  "counterparty": {"account_id": "X-771", "bank": "Eastern Bank",
                   "name": "Rakib Traders", "first_seen": null},
  "memo": "invest bonus"
}'
```

```json
{
  "decision": "HOLD",
  "reason_codes": ["ACCOUNT_TAKEOVER"],
  "matched_rules": ["R-ATO-03"],
  "actions": [],
  "balance_after": 105000,
  "facts": {
    "counterparty.is_new": true,
    "f.failed_logins_45m": 2,
    "f.mins_since_sim_swap": 15,
    "f.out_count_10m": 0
  },
  "explanation": "Decision HOLD for TRANSFER seq=6."
}
```

*Illustrative values; the session must have been opened with `SESSION_START` first.*
</details>

<details>
<summary><b>Non-money event</b> → plain ACK</summary>

```json
{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}
```
</details>

<details>
<summary><b>Errors</b></summary>

| Status | `error` | When |
| :--- | :--- | :--- |
| `400` | `MALFORMED_JSON` | Body is not a JSON object |
| `400` | `MISSING_FIELD` | Required field absent or null |
| `400` | `INVALID_FIELD` | Wrong type or impossible value |
| `400` | `UNKNOWN_TYPE` | `type` is not an event type |
| `400` | `UNKNOWN_SESSION` | No `SESSION_START` for this `session_id` |
| `400` | `UNKNOWN_ACCOUNT` | Account not in `config.accounts` |
| `409` | `PAYLOAD_MISMATCH` | Known `seq`, different payload |
| `409` | `STALE_SEQ` | The night already moved past this `seq` |
| `422` | `COMPILATION_FAILED` | Ruleset could not be compiled; previous ruleset stays in force |

</details>

---

## ⚡ Run It

### Local

```bash
pip install -r requirements.txt
export OPENAI_API_KEY="sk-..."            # and/or GEMINI_API_KEY
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

### Docker

```bash
docker build -t night-watch .
docker run -d --name night-watch --restart unless-stopped \
  -p 8000:8000 -e OPENAI_API_KEY="sk-..." night-watch
```

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `OPENAI_API_KEY` | – | Rule compilation (OpenAI) |
| `GEMINI_API_KEY` | – | Fallback compiler (Gemini), used only when OpenAI fails |
| `NIGHT_WATCH_OPENAI_MODEL` | `gpt-4.1` | OpenAI model |
| `NIGHT_WATCH_GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model |

> Run exactly **one worker / one replica**: the night's state lives in memory.

---

## 🧪 Testing

```bash
pytest -v                                            # 27 tests, no API key needed
NIGHT_WATCH_LIVE_LLM=1 pytest tests/test_night0.py   # Night 0 through the real compiler
```

| Check | Result |
| :--- | :--- |
| Unit + integration suite | **27 / 27 passing** |
| `Night_Watch_Night_0.json` replay, incl. out-of-order wave `[4, 3]` | **exact match**, locally and on both live deployments |
| `/decide` latency, 300 sequential calls in process | **≈ 0.8 ms** average |
| 30 concurrent withdrawals on one account | no overdraft |

The suite covers all nine grading dimensions: facts & features, rule engine, concurrency, out-of-order handling, consequences, ledger, idempotency, validation and isolation.

---

## 🤖 AI Disclosure

- **Coding assistants:** Antigravity (Google DeepMind), Kiro CLI, Devin (Cognition)
- **LLM APIs at runtime:** OpenAI `gpt-4.1` for rule compilation only; Google Gemini `gemini-2.5-flash` as automatic fallback

<div align="center">

Built for **Byte City Bank** · RUET CSE Fest 2K27

</div>
