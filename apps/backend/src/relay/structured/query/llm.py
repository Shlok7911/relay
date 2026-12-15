"""OpenRouter / OpenAI structured-output planner and grounded result explainer.

Reuses the existing ``Settings`` provider configuration (``rag_llm_provider``,
``rag_llm_model``, ``openrouter_api_key`` / ``openai_api_key``) without
modifying ``relay.knowledge``. The model never produces executable SQL.
"""

import json
import time
from typing import Any, Protocol

from pydantic import ValidationError

from relay.core.config import Settings
from relay.core.llm_pace import before_model_request, retry_delay_seconds
from relay.core.logging import get_logger
from relay.structured.errors import StructuredError
from relay.structured.query.catalog import WorkspaceCatalog
from relay.structured.query.plan import DateOrder, PlannerDecision

logger = get_logger(__name__)

_PLAN_SCHEMA_NAME = "relay_structured_query_plan"
_EXPLAIN_SCHEMA_NAME = "relay_structured_query_explanation"
_MAX_COMPLETION_TOKENS = 4000
_RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
_AUTH_STATUS = frozenset({401, 403})
_COMPLETE_FINISH = frozenset({None, "stop"})
_DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
_SUPPORTED_PROVIDERS = frozenset({"openai", "openrouter"})

_PLANNER_INSTRUCTIONS = (
    "You translate business questions into a validated structured query plan over the workspace's "
    "uploaded datasets. You NEVER write SQL and NEVER invent numbers, IDs, or exchange rates.\n"
    "Rules:\n"
    "1. Use ONLY exact dataset_id, table_id, and column_id UUIDs from queryable_datasets.\n"
    "2. Never query unavailable_datasets (failed, processing, or empty). If the user asks about an "
    "unavailable dataset, set status='unsupported' and explain its status accurately.\n"
    "3. If the question is ambiguous—for example multiple datasets could answer it, a currency is "
    "unspecified on a multi-currency sheet, a date column has ambiguous slash dates, or no verified "
    "relationship exists for a requested join—set status='clarification', provide a concise "
    "clarification_question, and list short clarification_options. Do NOT guess.\n"
    "4. If no dataset or column contains the requested metric or field, set status='unsupported' "
    "and explain what is missing.\n"
    "5. For joins, use ONLY edges listed in verified_relationships (left_table -> right_table).\n"
    "6. For financial aggregations (SUM, AVG, MIN, MAX on monetary columns), ALWAYS either filter to "
    "the requested 3-letter ISO currency code OR include the table's currency column in both "
    "select and group_by. Never sum mixed currencies together.\n"
    "7. When aggregations are present, every column in select MUST also appear in group_by.\n"
    "8. Keep limit <= 200 (default 50). Use ISO YYYY-MM-DD dates in date_ranges and filters.\n"
    "9. Date columns are not interchangeable. Expenditure or spend may use only expense_date or "
    "transaction_date. Do not use a project start or end date, hire or joining date, invoice date, "
    "due date, payment date, purchase-order date, created_at, or updated_at as an expenditure date. "
    "Invoice totals use invoice_date. Payments use payment_date. Project counts by start use "
    "project_start_date. Employee counts by joining use hire_date. If no suitable date column exists, "
    "set status='unsupported' and name the missing date. Never substitute a different date.\n"
    "10. When the question asks which group is highest or lowest, return every group. Do not set "
    "limit to 1, because a tie must stay visible. Do not calculate the maximum yourself.\n"
    "11. If workspace_headcount is configured, unqualified headcount questions MUST use that "
    "dataset_id. An explicit dataset name in the question may use a different employee roster. "
    "If workspace_headcount is unconfigured and more than one roster exists, set status='clarification'. "
    "If it is unavailable, set status='clarification' and repeat the provided reason. Never pick "
    "another employee dataset silently.\n"
    "12. Never convert currencies or invent exchange rates. If a reporting currency is requested, "
    "keep original amounts and currencies in the plan; conversion is applied after execution."
)

_EXPLAINER_INSTRUCTIONS = (
    "You write a concise 1 to 3 sentence business answer grounded ONLY in the structured query result.\n"
    "Rules:\n"
    "1. State only numbers, labels, currencies, and counts present in the provided result.\n"
    "2. Never invent exchange rates, missing values, or external facts.\n"
    "3. If rows were excluded due to invalid values or formulas, mention the exclusion briefly.\n"
    "4. If no rows matched, state that clearly."
)

_CONDITION_WIRE: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["table_id", "column_id", "operator", "value", "values"],
    "properties": {
        "table_id": {"type": "string"},
        "column_id": {"type": "string"},
        "operator": {
            "type": "string",
            "enum": [
                "eq",
                "neq",
                "gt",
                "gte",
                "lt",
                "lte",
                "contains",
                "starts_with",
                "is_null",
                "is_not_null",
                "in",
            ],
        },
        "value": {"type": ["string", "number", "boolean", "null"]},
        "values": {
            "type": ["array", "null"],
            "items": {"type": ["string", "number", "boolean"]},
        },
    },
}

_SELECTION_WIRE: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["table_id", "column_id", "alias", "time_grain"],
    "properties": {
        "table_id": {"type": "string"},
        "column_id": {"type": "string"},
        "alias": {"type": ["string", "null"]},
        "time_grain": {"type": ["string", "null"], "enum": ["day", "month", "quarter", "year", None]},
    },
}

_PLAN_WIRE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "status",
        "interpreted_intent",
        "plan",
        "clarification_question",
        "clarification_options",
        "reason",
    ],
    "properties": {
        "status": {"type": "string", "enum": ["plan", "clarification", "unsupported"]},
        "interpreted_intent": {"type": ["string", "null"]},
        "clarification_question": {"type": ["string", "null"]},
        "clarification_options": {"type": "array", "items": {"type": "string"}},
        "reason": {"type": ["string", "null"]},
        "plan": {
            "type": ["object", "null"],
            "additionalProperties": False,
            "required": [
                "interpreted_intent",
                "source",
                "joins",
                "select",
                "aggregations",
                "filters",
                "date_ranges",
                "group_by",
                "sort",
                "limit",
                "date_order",
            ],
            "properties": {
                "interpreted_intent": {"type": "string"},
                "source": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["dataset_id", "table_id"],
                    "properties": {
                        "dataset_id": {"type": "string"},
                        "table_id": {"type": "string"},
                    },
                },
                "joins": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": [
                            "left_table_id",
                            "left_column_id",
                            "right_dataset_id",
                            "right_table_id",
                            "right_column_id",
                            "join_type",
                        ],
                        "properties": {
                            "left_table_id": {"type": "string"},
                            "left_column_id": {"type": "string"},
                            "right_dataset_id": {"type": "string"},
                            "right_table_id": {"type": "string"},
                            "right_column_id": {"type": "string"},
                            "join_type": {"type": "string", "enum": ["inner", "left"]},
                        },
                    },
                },
                "select": {"type": "array", "items": _SELECTION_WIRE},
                "aggregations": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["function", "table_id", "column_id", "distinct", "alias"],
                        "properties": {
                            "function": {"type": "string", "enum": ["count", "sum", "avg", "min", "max"]},
                            "table_id": {"type": "string"},
                            "column_id": {"type": ["string", "null"]},
                            "distinct": {"type": "boolean"},
                            "alias": {"type": "string"},
                        },
                    },
                },
                "filters": {
                    "type": ["object", "null"],
                    "additionalProperties": False,
                    "required": ["logic", "conditions", "groups"],
                    "properties": {
                        "logic": {"type": "string", "enum": ["and", "or"]},
                        "conditions": {"type": "array", "items": _CONDITION_WIRE},
                        "groups": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["logic", "conditions"],
                                "properties": {
                                    "logic": {"type": "string", "enum": ["and", "or"]},
                                    "conditions": {"type": "array", "items": _CONDITION_WIRE},
                                },
                            },
                        },
                    },
                },
                "date_ranges": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["table_id", "column_id", "start", "end", "inclusive"],
                        "properties": {
                            "table_id": {"type": "string"},
                            "column_id": {"type": "string"},
                            "start": {"type": ["string", "null"]},
                            "end": {"type": ["string", "null"]},
                            "inclusive": {"type": "boolean"},
                        },
                    },
                },
                "group_by": {"type": "array", "items": _SELECTION_WIRE},
                "sort": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["target", "direction"],
                        "properties": {
                            "target": {"type": "string"},
                            "direction": {"type": "string", "enum": ["asc", "desc"]},
                        },
                    },
                },
                "limit": {"type": "integer"},
                "date_order": {"type": ["string", "null"], "enum": ["mdy", "dmy", None]},
            },
        },
    },
}

_EXPLAIN_WIRE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["answer"],
    "properties": {
        "answer": {"type": "string"},
    },
}


class StructuredQueryPlanner(Protocol):
    def plan(
        self,
        question: str,
        catalog: WorkspaceCatalog,
        *,
        date_order: DateOrder | None = None,
    ) -> PlannerDecision: ...


class StructuredAnswerExplainer(Protocol):
    def explain(self, question: str, result_summary: dict[str, Any]) -> str: ...


class OpenAIStructuredQueryPlanner:
    """OpenRouter/OpenAI Chat Completions adapter producing validated PlannerDecisions."""

    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        self._settings = settings
        self._client = client
        self.provider = _provider_name(settings)
        self.model = settings.rag_llm_model.strip()

    def plan(
        self,
        question: str,
        catalog: WorkspaceCatalog,
        *,
        date_order: DateOrder | None = None,
    ) -> PlannerDecision:
        client = self._client if self._client is not None else _live_client(self._settings)
        user_payload = {
            "question": question,
            "date_order_hint": date_order,
            "catalog": catalog.render_for_llm(),
        }
        messages = [
            {"role": "system", "content": _PLANNER_INSTRUCTIONS},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ]
        body = _completion_request(self._settings, messages, _PLAN_SCHEMA_NAME, _PLAN_WIRE_SCHEMA)
        raw = _complete_json(self._settings, client, body, retry_on_length=True)
        try:
            return PlannerDecision.model_validate(raw)
        except ValidationError as exc:
            logger.warning("structured query planner returned invalid plan: %s", exc)
            raise StructuredError(
                "invalid_model_output",
                "The assistant returned an invalid query plan. Please rephrase your question.",
                status_code=502,
            ) from exc


class OpenAIStructuredAnswerExplainer:
    """OpenRouter/OpenAI adapter turning executed query results into a concise summary."""

    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        self._settings = settings
        self._client = client
        self.provider = _provider_name(settings)
        self.model = settings.rag_llm_model.strip()

    def explain(self, question: str, result_summary: dict[str, Any]) -> str:
        client = self._client if self._client is not None else _live_client(self._settings)
        messages = [
            {"role": "system", "content": _EXPLAINER_INSTRUCTIONS},
            {
                "role": "user",
                "content": json.dumps({"question": question, "result": result_summary}, ensure_ascii=False),
            },
        ]
        body = _completion_request(self._settings, messages, _EXPLAIN_SCHEMA_NAME, _EXPLAIN_WIRE_SCHEMA)
        raw = _complete_json(self._settings, client, body, retry_on_length=False)
        answer = raw.get("answer") if isinstance(raw, dict) else None
        if not isinstance(answer, str) or not answer.strip():
            raise StructuredError(
                "invalid_model_output",
                "The assistant could not summarize the query result.",
                status_code=502,
            )
        return answer.strip()


def build_query_planner(settings: Settings, *, client: Any | None = None) -> OpenAIStructuredQueryPlanner:
    _require_provider_config(settings)
    return OpenAIStructuredQueryPlanner(settings, client=client)


def build_answer_explainer(settings: Settings, *, client: Any | None = None) -> OpenAIStructuredAnswerExplainer:
    _require_provider_config(settings)
    return OpenAIStructuredAnswerExplainer(settings, client=client)


def deterministic_explanation(
    *,
    interpreted_intent: str,
    rows: list[dict[str, Any]],
    matched_record_count: int,
    total_row_count: int | None,
    aggregations: list[dict[str, Any]],
    warnings: list[str],
    total_excluded: int,
) -> str:
    """Grounded deterministic explanation used as fallback or in deterministic tests."""

    if matched_record_count == 0 or not rows:
        return f"No matching records were found for: {interpreted_intent}."
    if aggregations and len(rows) == 1:
        parts = []
        for agg in aggregations:
            val = agg.get("value")
            ccy = agg.get("currency")
            rendered = "N/A" if val is None else (f"{val:,.2f}" if isinstance(val, float) else f"{val:,}" if isinstance(val, int) else str(val))
            if ccy and val is not None:
                rendered = f"{ccy} {rendered}"
            parts.append(f"{agg['label']} = {rendered}")
        base = f"Across {matched_record_count:,} matching record(s): {'; '.join(parts)}."
    else:
        total = total_row_count if total_row_count is not None else len(rows)
        if total > len(rows):
            base = f"Showing {len(rows):,} of {total:,} result row(s) from {matched_record_count:,} matching record(s)."
        else:
            base = f"Returned {len(rows):,} result row(s) from {matched_record_count:,} matching record(s)."
    if total_excluded > 0:
        base += f" Note: {total_excluded:,} cell value(s) were excluded due to invalid data or un-evaluated formulas."
    elif warnings:
        base += f" Note: {warnings[0]}"
    return base


def _require_provider_config(settings: Settings) -> None:
    provider = _provider_name(settings)
    if provider not in _SUPPORTED_PROVIDERS:
        raise StructuredError(
            "assistant_provider_unsupported",
            "The configured assistant provider is not supported.",
            status_code=503,
        )
    if not _api_key(settings, provider) or not settings.rag_llm_model.strip():
        hint = (
            "Set OPENROUTER_API_KEY and RAG_LLM_MODEL before asking a structured question."
            if provider == "openrouter"
            else "Set OPENAI_API_KEY and RAG_LLM_MODEL before asking a structured question."
        )
        raise StructuredError("assistant_not_configured", hint, status_code=503)


def _completion_request(
    settings: Settings,
    messages: list[dict[str, str]],
    schema_name: str,
    wire_schema: dict[str, Any],
) -> dict[str, Any]:
    provider = _provider_name(settings)
    body: dict[str, Any] = {
        "model": settings.rag_llm_model.strip(),
        "temperature": 0,
        "max_completion_tokens": _MAX_COMPLETION_TOKENS,
        "messages": messages,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "strict": True, "schema": wire_schema},
        },
    }
    if provider == "openai":
        body["store"] = False
    if provider == "openrouter":
        body["extra_body"] = {
            "provider": {"require_parameters": True},
            "reasoning": {"effort": "low"},
        }
    return body


def _complete_json(
    settings: Settings,
    client: Any,
    body: dict[str, Any],
    *,
    retry_on_length: bool,
) -> dict[str, Any]:
    parsed, truncated = _call_once(settings, client, body)
    if parsed is not None:
        return parsed
    if truncated and retry_on_length:
        shorter = dict(body)
        shorter["messages"] = [
            *body["messages"],
            {"role": "user", "content": "The previous reply was cut off. Return one compact JSON object only."},
        ]
        parsed, _ = _call_once(settings, client, shorter)
        if parsed is not None:
            return parsed
    raise StructuredError(
        "invalid_model_output",
        "The assistant returned an unusable response for this query.",
        status_code=502,
    )


def _call_once(settings: Settings, client: Any, body: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    attempts = max(0, settings.llm_max_retries) + 1
    last_error: StructuredError | None = None
    started = time.monotonic()
    for attempt in range(1, attempts + 1):
        before_model_request(settings)
        try:
            completion = client.chat.completions.create(**body)
        except Exception as exc:
            last_error = _error_for_exception(exc)
            if attempt >= attempts or not _retryable(exc):
                raise last_error from exc
            delay = retry_delay_seconds(settings, exc, attempt, started)
            if delay is None:
                raise last_error from exc
            if delay > 0:
                time.sleep(delay)
            continue
        return _parse_completion(completion)
    if last_error is not None:
        raise last_error
    raise StructuredError("assistant_unavailable", "The assistant is unavailable.", status_code=503)


def _parse_completion(completion: Any) -> tuple[dict[str, Any] | None, bool]:
    choices = getattr(completion, "choices", None) or []
    if not choices:
        return None, False
    choice = choices[0]
    finish = getattr(choice, "finish_reason", None)
    message = getattr(choice, "message", None)
    if message is not None and getattr(message, "refusal", None):
        raise StructuredError(
            "invalid_model_output",
            "The assistant refused to generate a query plan for that request.",
            status_code=502,
        )
    content = getattr(message, "content", None) if message is not None else None
    parsed = _try_json(content) if isinstance(content, str) and content.strip() else None
    if parsed is not None and finish in _COMPLETE_FINISH | {"length"}:
        return parsed, False
    if finish == "length":
        return None, True
    return None, False


def _try_json(content: str) -> dict[str, Any] | None:
    try:
        loaded = json.loads(content)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _live_client(settings: Settings) -> Any:
    from relay.knowledge.chat import _live_client as build_chat_client

    return build_chat_client(settings)


def _provider_name(settings: Settings) -> str:
    return settings.rag_llm_provider.strip().lower()


def _api_key(settings: Settings, provider: str) -> str | None:
    if provider == "openrouter":
        return settings.openrouter_api_key
    return settings.openai_api_key


def _retryable(exc: BaseException) -> bool:
    names = {item.__name__ for item in type(exc).mro()}
    if names & {"APITimeoutError", "APIConnectionError"}:
        return True
    status = getattr(exc, "status_code", None)
    return isinstance(status, int) and status in _RETRYABLE_STATUS


def _error_for_exception(exc: BaseException) -> StructuredError:
    names = {item.__name__ for item in type(exc).mro()}
    status = getattr(exc, "status_code", None)
    status = status if isinstance(status, int) else None
    logger.warning("structured query llm failed status=%s error=%s", status, type(exc).__name__)
    if "APITimeoutError" in names:
        return StructuredError("assistant_unavailable", "The assistant timed out.", status_code=503)
    if status in _AUTH_STATUS:
        return StructuredError(
            "assistant_unauthorized",
            "The assistant provider rejected the API key.",
            status_code=503,
        )
    if status == 402:
        return StructuredError(
            "assistant_insufficient_credits",
            "The assistant provider has insufficient credits.",
            status_code=503,
        )
    if status == 429:
        return StructuredError(
            "assistant_unavailable",
            "The assistant provider rate-limited the request.",
            status_code=503,
        )
    if status in _RETRYABLE_STATUS or "APIConnectionError" in names:
        return StructuredError("assistant_unavailable", "The assistant is unavailable.", status_code=503)
    return StructuredError("invalid_model_output", "The assistant returned an unusable response.", status_code=502)
