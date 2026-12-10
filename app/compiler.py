from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from app.features import FEATURE_SPECS
from app.models import (
    BUILTIN_FACTS,
    VALID_AGE_BANDS,
    VALID_DECISIONS,
    VALID_ENTRY_MODES,
    VALID_OPERATORS,
    VALID_RAILS,
    VALID_REASONS,
    VALID_SEGMENTS,
    CompiledRule,
)


class CompilationError(Exception):
    pass


# Cache: exact rule text -> (when, then_decision, then_reason, freeze, stop)
_RULE_CACHE: dict[str, tuple[dict[str, Any], str, str, bool, bool]] = {}

_SYSTEM_PROMPT = """You are a strict compiler that translates English fraud-detection rules into a JSON AST for the Night Watch engine.

Return ONLY a JSON object with this exact schema:
{
  "when": <ASTNode>,
  "then": {
    "decision": "APPROVE" | "HOLD" | "DECLINE",
    "reason": "<REASON_CODE_STRING>",
    "freeze": true | false
  },
  "stop": true | false
}

ASTNode is one of:
- {"all": [<ASTNode>, ...]}
- {"any": [<ASTNode>, ...]}
- {"not": <ASTNode>}
- {"fact": "<fact_name>", "op": "<op>", "value": <value>}  (omit "value" for op="is_missing")

Valid operators: "eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing".

Wording conventions:
- "X or more" / "at least X" -> "gte"
- "more than X" / "greater than X" / "over X" -> "gt"
- "X or less" / "at most X" -> "lte"
- "less than X" / "fewer than X" / "under X" -> "lt"
- "the number 1" -> integer 1; quoted "7000" -> string "7000". Never coerce types.
- "is missing" / "not present" / "absent" -> op "is_missing".
- "freeze" can ONLY be true when decision is "DECLINE"; otherwise false.
- Default "stop" is false unless the rule says to stop / short-circuit / halt further rules.
- Default "reason" is "NONE" if no reason code is specified.

Built-in facts:
- account.balance
- txn.hour
- txn.geo_is_home
- txn.amount_pct_of_monthly_avg
- counterparty.is_new
- counterparty.first_seen_days
- counterparty.confirmed_fraud
- counterparty.mins_since_beneficiary_add

Event fields (prefix with "event."):
- event.type: LOGIN, DEVICE_CHANGE, SIM_SWAP, PASSWORD_RESET, BENEFICIARY_ADD, TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY, SALARY_CREDIT, REMITTANCE_IN, ANALYST_VERDICT
- event.amount, event.account_id, event.geo, event.device_id, event.rail (NPSB, BEFTN, RTGS, INTERNAL), event.memo
- event.customer.id, event.customer.segment (STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL), event.customer.age_band (18-25, 26-35, 36-45, 46-59, 60+), event.customer.account_age_days, event.customer.last_active_days, event.customer.avg_monthly_out, event.customer.home_geo
- event.counterparty.account_id, event.counterparty.bank, event.counterparty.name, event.counterparty.first_seen
- event.agent_id, event.card_id, event.merchant.id, event.merchant.category, event.merchant.country, event.entry_mode (ONLINE, POS)
- event.biller_category, event.source, event.source_country, event.success, event.old_device_id, event.new_device_id, event.method
- event.beneficiary.account_id, event.beneficiary.bank, event.beneficiary.name, event.ref_seq, event.verdict (FRAUD, LEGIT)

Known f.* features:
- f.agents_90m: distinct event.agent_id among earlier MFS_CASHOUT of same account_id in 90m (INCLUDES current). 0 if none.
- f.bills_20m: count earlier BILL_PAY of same account_id in 20m. 0 if none.
- f.card_30m: count earlier CARD_TXN of same card_id in 30m. 0 if none.
- f.card_cnt_5m: count earlier CARD_TXN of same card_id in 5m. 0 if none.
- f.card_count_10m: count earlier CARD_TXN of same card_id in 10m. 0 if none.
- f.card_max_120m: max event.amount among earlier CARD_TXN of same card_id in 120m (INCLUDES current). Missing if none.
- f.card_max_30m: max event.amount among earlier CARD_TXN of same card_id in 30m. Missing if none.
- f.card_txn_15m: count earlier CARD_TXN of same card_id in 15m. 0 if none.
- f.cash_count_60m: count earlier MFS_CASHOUT of same customer.id in 60m. 0 if none.
- f.cash_max_45m: max event.amount among earlier MFS_CASHOUT of same account_id in 45m. Missing if none.
- f.cashouts_10m: count earlier MFS_CASHOUT of same account_id in 10m. 0 if none.
- f.cp_senders_30m: distinct event.account_id among earlier TRANSFER of same counterparty.account_id in 30m (INCLUDES current). 0 if none.
- f.cust_amt_60m: sum event.amount over earlier TRANSFER/LOGIN of same customer.id in 60m. 0 if none.
- f.dev_big_60m: count earlier TRANSFER/MFS_CASHOUT of same device_id with amount >= 10000 in 60m. 0 if none.
- f.dev_fail_30m: count earlier LOGIN of same device_id with success=false in 30m. 0 if none.
- f.dev_people_60m: distinct customer.id among earlier LOGIN/TRANSFER of same device_id in 60m. 0 if none.
- f.devices_60m: distinct device_id among earlier LOGIN of same customer.id in 60m. 0 if none.
- f.failed_25m: count earlier LOGIN of same customer.id with success=false in 25m. 0 if none.
- f.failed_logins_20m, f.failed_logins_30m, f.failed_logins_45m, f.failed_logins_60m: count earlier LOGIN of same customer.id with success=false in N m. 0 if none.
- f.last_memo: event.memo of latest earlier TRANSFER of same account_id. Missing if none or no memo.
- f.last_out_memo: event.memo of latest earlier TRANSFER/MFS_CASHOUT of same account_id. Missing if none or no memo.
- f.last_reset_method: event.method of latest earlier PASSWORD_RESET of same customer.id. Missing if none.
- f.mins_since_device_change: whole mins since latest earlier DEVICE_CHANGE of same customer.id. Missing if none.
- f.mins_since_fail: whole mins since latest earlier failed LOGIN of same customer.id. Missing if none.
- f.mins_since_login: whole mins since latest earlier successful LOGIN of same customer.id. Missing if none.
- f.mins_since_out: whole mins since latest earlier money-out (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY) of same account_id. Missing if none.
- f.mins_since_reset: whole mins since latest earlier PASSWORD_RESET of same customer.id. Missing if none.
- f.mins_since_sim_swap: whole mins since latest earlier SIM_SWAP of same customer.id. Missing if none.
- f.new_device: event.new_device_id of latest earlier DEVICE_CHANGE of same customer.id. Missing if none.
- f.out_cnt_60m: count earlier money-out of same account_id in 60m. 0 if none.
- f.out_count_10m, f.out_count_15m, f.out_count_20m, f.out_count_25m, f.out_count_30m: count earlier money-out of same account_id in N m. 0 if none.
- f.out_new_sum_90m: sum event.amount over earlier TRANSFER of same account_id with counterparty.first_seen=null in 90m. 0 if none.
- f.out_sum_30m_inc: sum event.amount over earlier money-out of same account_id in 30m (INCLUDES current). 0 if none.
- f.out_sum_15m, f.out_sum_30m, f.out_sum_60m, f.out_sum_90m: sum event.amount over earlier money-out of same account_id in N m. 0 if none.
- f.payers_60m: distinct event.account_id among earlier TRANSFER of same counterparty.account_id in 60m. 0 if none.
- f.senders_15m: distinct event.account_id among earlier TRANSFER of same counterparty.account_id in 15m (INCLUDES current). 0 if none.
- f.senders_to_cp_60m: distinct event.account_id among earlier TRANSFER of same counterparty.account_id in 60m (INCLUDES current). 0 if none.
- f.small_card_10m: count earlier CARD_TXN of same card_id with amount <= 100 in 10m. 0 if none.
- f.tr_max_60m: max event.amount among earlier TRANSFER of same account_id in 60m. Missing if none.

Reason codes: ACCOUNT_TAKEOVER, MULE_ACTIVITY, SOCIAL_ENGINEERING_SCAM, CARD_TESTING, DORMANT_REACTIVATION, NONE.

CRITICAL ANTI-HALLUCINATION RULE:
If the English text references a metric, time window, or field NOT in the Keyword Table above (for example, a risk score or a 45-minute outgoing count), emit a synthetic unknown key like "f.__unknown__" — NEVER approximate it to a nearby feature.

Few-shot examples:
Rule: "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules."
Output:
{"when":{"all":[{"fact":"f.mins_since_sim_swap","op":"lte","value":60},{"fact":"counterparty.is_new","op":"eq","value":true},{"any":[{"fact":"event.amount","op":"gte","value":50000},{"fact":"f.out_count_10m","op":"gte","value":1}]}]},"then":{"decision":"DECLINE","reason":"ACCOUNT_TAKEOVER","freeze":true},"stop":true}

Rule: "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest."
Output:
{"when":{"all":[{"fact":"f.failed_logins_45m","op":"gte","value":2},{"fact":"f.mins_since_sim_swap","op":"lte","value":60}]},"then":{"decision":"HOLD","reason":"ACCOUNT_TAKEOVER","freeze":false},"stop":false}
"""


def validate_ast_node(node: Any) -> None:
    if type(node) is not dict:
        raise CompilationError("AST node must be a dict")

    if "all" in node:
        if len(node) != 1 or type(node["all"]) is not list:
            raise CompilationError("Invalid 'all' node")
        for child in node["all"]:
            validate_ast_node(child)
        return

    if "any" in node:
        if len(node) != 1 or type(node["any"]) is not list:
            raise CompilationError("Invalid 'any' node")
        for child in node["any"]:
            validate_ast_node(child)
        return

    if "not" in node:
        if len(node) != 1:
            raise CompilationError("Invalid 'not' node")
        validate_ast_node(node["not"])
        return

    if "fact" not in node or "op" not in node:
        raise CompilationError("Predicate node must have 'fact' and 'op'")

    fact = node["fact"]
    op = node["op"]
    if type(fact) is not str or not fact:
        raise CompilationError("Invalid fact name")
    if op not in VALID_OPERATORS:
        raise CompilationError(f"Invalid operator: {op}")

    if op == "is_missing":
        return

    if "value" not in node:
        raise CompilationError(f"Operator {op} requires 'value'")

    val = node["value"]
    if op in ("gt", "gte", "lt", "lte"):
        if type(val) is not int:
            raise CompilationError(f"Operator {op} requires integer value")
    elif op in ("in", "not_in"):
        if type(val) is not list:
            raise CompilationError(f"Operator {op} requires list value")
    elif op == "contains_any":
        if type(val) is not list or not all(type(x) is str for x in val):
            raise CompilationError("Operator contains_any requires list of strings")


def validate_compiled_payload(data: Any) -> tuple[dict[str, Any], str, str, bool, bool]:
    if type(data) is not dict:
        raise CompilationError("Compiled output must be a JSON object")
    if "when" not in data or "then" not in data:
        raise CompilationError("Compiled output missing 'when' or 'then'")

    validate_ast_node(data["when"])

    then = data["then"]
    if type(then) is not dict:
        raise CompilationError("'then' must be an object")
    decision = then.get("decision")
    if decision not in VALID_DECISIONS:
        raise CompilationError(f"Invalid decision: {decision}")
    reason = then.get("reason", "NONE")
    if reason not in VALID_REASONS:
        raise CompilationError(f"Invalid reason: {reason}")
    freeze = then.get("freeze", False)
    if type(freeze) is not bool:
        raise CompilationError("'freeze' must be a boolean")
    if freeze and decision != "DECLINE":
        raise CompilationError("'freeze' can only be true when decision is DECLINE")

    stop = data.get("stop", False)
    if type(stop) is not bool:
        raise CompilationError("'stop' must be a boolean")

    return data["when"], decision, reason, freeze, stop


async def _call_gemini(prompt: str) -> dict[str, Any]:
    from google import genai
    from google.genai import types

    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    client = genai.Client(api_key=api_key)
    resp = await asyncio.to_thread(
        client.models.generate_content,
        model=os.environ.get("NIGHT_WATCH_GEMINI_MODEL", "gemini-2.5-flash"),
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=_SYSTEM_PROMPT,
            temperature=0.0,
            response_mime_type="application/json",
        ),
    )
    return json.loads(resp.text)


_OPENAI_CLIENT: Any = None


def _get_openai_client() -> Any:
    global _OPENAI_CLIENT
    if _OPENAI_CLIENT is None:
        from openai import AsyncOpenAI

        _OPENAI_CLIENT = AsyncOpenAI(
            api_key=os.environ.get("OPENAI_API_KEY"),
            base_url=os.environ.get("OPENAI_BASE_URL") or None,
        )
    return _OPENAI_CLIENT


async def _call_openai(prompt: str) -> dict[str, Any]:
    client = _get_openai_client()
    resp = await client.chat.completions.create(
        model=os.environ.get("NIGHT_WATCH_OPENAI_MODEL", "gpt-4.1"),
        temperature=0.0,
        max_tokens=1500,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
    )
    content = resp.choices[0].message.content or "{}"
    return json.loads(content)


async def _compile_via_llm(text: str) -> tuple[dict[str, Any], str, str, bool, bool]:
    has_gemini = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    has_openai = bool(os.environ.get("OPENAI_API_KEY"))
    if not has_gemini and not has_openai:
        raise CompilationError("No LLM API key configured (GEMINI_API_KEY or OPENAI_API_KEY)")

    loop = asyncio.get_running_loop()
    deadline = loop.time() + 6.8
    single_provider = (has_gemini and not has_openai) or (has_openai and not has_gemini)
    first_timeout = 5.5 if single_provider else 3.5
    last_err: str = ""
    for attempt in range(2):
        remaining = deadline - loop.time()
        if remaining <= 0.2:
            break
        prompt = f"Compile this rule:\n{text}"
        if attempt == 1 and last_err:
            prompt += f"\n\nPrevious output failed validation with error: {last_err}. Fix it and return valid JSON."

        raw: dict[str, Any] | None = None
        if has_gemini:
            per_call = min(first_timeout, max(0.2, deadline - loop.time()))
            try:
                raw = await asyncio.wait_for(_call_gemini(prompt), timeout=per_call)
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                raw = None

        if raw is None and has_openai:
            per_call = min(first_timeout, max(0.2, deadline - loop.time()))
            if per_call > 0.2:
                try:
                    raw = await asyncio.wait_for(_call_openai(prompt), timeout=per_call)
                except Exception as exc:
                    last_err = f"{type(exc).__name__}: {exc}"
                    raw = None

        if raw is not None:
            try:
                return validate_compiled_payload(raw)
            except CompilationError as exc:
                last_err = str(exc)

    raise CompilationError(f"Failed to compile rule: {last_err}")


def _apply_outcome_words(
    text: str, compiled: tuple[dict[str, Any], str, str, bool, bool]
) -> tuple[dict[str, Any], str, str, bool, bool]:
    """Pin freeze/stop to the fixed outcome words of Rule Language 1.7 instead of trusting the model."""
    when, decision, reason, freeze, stop = compiled
    low = text.lower().replace("’", "'")
    freeze = decision == "DECLINE" and "freeze the account" in low
    says_stop = "check any further rules" in low
    says_continue = "keep checking the rest" in low
    if says_stop != says_continue:
        stop = says_stop
    return when, decision, reason, freeze, stop


async def compile_single_rule(rule: dict[str, Any]) -> CompiledRule:
    rule_id = rule["id"]
    priority = rule["priority"]
    enabled = rule.get("enabled", True)

    if not enabled:
        return CompiledRule(
            id=rule_id,
            priority=priority,
            enabled=False,
            stop=False,
            when={"all": []},
            then_decision="APPROVE",
            then_reason="NONE",
            freeze=False,
        )

    # Support pre-compiled ASTs in tests or direct rule payloads
    if "when" in rule and "then" in rule:
        when, decision, reason, freeze, stop = validate_compiled_payload(rule)
        return CompiledRule(
            id=rule_id,
            priority=priority,
            enabled=True,
            stop=stop,
            when=when,
            then_decision=decision,  # type: ignore[arg-type]
            then_reason=reason,
            freeze=freeze,
        )

    text = rule.get("text")
    if type(text) is not str or not text.strip():
        raise CompilationError(f"Rule {rule_id} missing text")

    cached = _RULE_CACHE.get(text)
    if cached is not None:
        when, decision, reason, freeze, stop = cached
    else:
        compiled = _apply_outcome_words(text, await _compile_via_llm(text))
        _RULE_CACHE[text] = compiled
        when, decision, reason, freeze, stop = compiled

    return CompiledRule(
        id=rule_id,
        priority=priority,
        enabled=True,
        stop=stop,
        when=when,
        then_decision=decision,  # type: ignore[arg-type]
        then_reason=reason,
        freeze=freeze,
    )


async def compile_ruleset(raw_rules: list[dict[str, Any]]) -> list[CompiledRule]:
    tasks = [compile_single_rule(r) for r in raw_rules]
    return list(await asyncio.gather(*tasks))
