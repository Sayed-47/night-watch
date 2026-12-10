# Night Watch

Deterministic, stateful, real-time fraud-rule engine built with **Python 3.12**, **FastAPI**, and **Uvicorn** (`--workers 1` in-memory async architecture).

## Architecture

- `app/main.py`: FastAPI entrypoint (`GET /health`, `POST /decide`).
- `app/validator.py`: Strict 7-stage request validation (`400` error codes) before sequencer state mutation.
- `app/session.py`: Per-session `asyncio.Lock` serialization, out-of-order (OOO) `seq` buffering, non-resetting `gap_timeout_ms` timer, type-strict canonical payload comparison, and idempotency cache.
- `app/ledger.py`: Per-session account balances, `INTERNAL` transfer credits, open holds, hourly hold capacity buckets, account freezes, and `ANALYST_VERDICT` resolution.
- `app/features.py`: 8 built-in facts and declarative `FeatureSpec` engine for `f.*` time-windowed features.
- `app/evaluator.py`: Strict-typed AST rule evaluator, priority/ID sorting, `stop` short-circuiting, multi-rule severity combination (`DECLINE > HOLD > APPROVE`), hold capacity override, and freeze actions.
- `app/compiler.py`: Parallel structured-output LLM rule compiler with in-memory caching, strict AST validation, and 1-retry fallback.

## Running Locally

```bash
pip install -r requirements.txt
export GEMINI_API_KEY="your-key"
# Optional fallback:
export OPENAI_API_KEY="your-key"

uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

## Running Tests

```bash
pytest -v
```

## AI Coding Assistants & LLM APIs Used

- **AI Coding Assistant**: Antigravity (Google DeepMind)
- **LLM APIs**: Google Gemini (`gemini-2.5-flash`), OpenAI (`gpt-4.1-mini` / `gpt-4o-mini` fallback)
