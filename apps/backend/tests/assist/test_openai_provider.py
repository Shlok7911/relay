"""OpenAI mapping-assist adapter. The SDK is not imported and no network call is made."""

import hashlib
import json
import logging
import sys
from types import SimpleNamespace

import pytest

from relay.core.config import Settings
from relay.ingestion.assist.context import SourceColumn, build_assist_context
from relay.ingestion.assist.openai_provider import (
    CHAT_COMPLETIONS_PATH,
    MAX_COMPLETION_TOKENS,
    SCHEMA_NAME,
    OpenAIMappingModel,
    build_chat_messages,
    build_openai_model,
    client_kwargs,
    field_payload,
    is_retryable,
    strict_response_format,
    wait_seconds,
)
from relay.ingestion.assist.policy import DeterministicCandidate
from relay.ingestion.assist.provider import ProviderError
from relay.registry.catalog import SCHEMA_VERSION, get_registry
from relay.registry.types import CanonicalField, FieldType
from relay.schemas.mapping import ColumnProfile

SECRET_SAMPLE = "UNIQUE-SAMPLE-TOKEN"
SECRET_PROFILE = "PROFILE-SECRET-ID"
SECRET_FINGERPRINT = "FINGERPRINT-SECRET"
SECRET_COMPLETION = "UNIQUE-COMPLETION-TOKEN"
SECRET_HEADER = "UNIQUE-HEADER-TOKEN"


class APITimeoutError(Exception):
    pass


class APIConnectionError(Exception):
    pass


class APIStatusError(Exception):
    def __init__(self, status_code: int, headers: dict | None = None) -> None:
        super().__init__("status")
        self.status_code = status_code
        self.response = SimpleNamespace(headers=headers or {})


class FakeCompletions:
    def __init__(self, outcomes: list) -> None:
        self.outcomes = outcomes
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeClient:
    def __init__(self, outcomes: list) -> None:
        self.chat = SimpleNamespace(completions=FakeCompletions(outcomes))
        self.responses = SimpleNamespace(create=self._responses)

    def _responses(self, **kwargs):
        raise AssertionError("responses API must not be used")


def settings(**overrides) -> Settings:
    values = {
        "_env_file": None,
        "openai_api_key": "test-key",
        "llm_model": "gpt-test",
        "llm_timeout_seconds": 20,
        "llm_max_retries": 2,
        "llm_include_samples": False,
        "llm_mapping_enabled": False,
        "llm_prompt_version": "m8.1",
    }
    values.update(overrides)
    return Settings(**values)


def custom() -> DeterministicCandidate:
    return DeterministicCandidate("custom", None, 0.2, ("no canonical synonym",))


def context(*columns: SourceColumn):
    return build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint=SECRET_FINGERPRINT,
        saved_profile_id=SECRET_PROFILE,
        saved_profile_version=4,
        columns=columns or (eligible_column(),),
    )


def eligible_column(name: str = SECRET_HEADER, ordinal: int = 1, **profile_kwargs) -> SourceColumn:
    return SourceColumn(
        "Employees",
        "employee",
        ColumnProfile(source_name=name, ordinal=ordinal, inferred_type="string", **profile_kwargs),
        (custom(),),
    )


def success_body() -> str:
    return json.dumps(
        {
            "suggestions": [
                {
                    "sheet_name": "Employees",
                    "source_field": SECRET_HEADER,
                    "canonical_field": "employment_status",
                    "suggestion_type": "map",
                    "model_confidence": 0.8,
                    "explanation": "Employment state.",
                    "evidence": [],
                    "alternatives": [],
                    "review_required": True,
                }
            ]
        }
    )


def completion(content: str | None, *, finish: str = "stop", refusal: str | None = None, usage=None, **kwargs):
    message = SimpleNamespace(content=content, refusal=refusal)
    choice = SimpleNamespace(message=message, finish_reason=finish)
    return SimpleNamespace(
        id=kwargs.get("completion_id", "chatcmpl-1"),
        model=kwargs.get("model", "gpt-test-2026"),
        system_fingerprint=kwargs.get("system_fingerprint", "fp-1"),
        service_tier=kwargs.get("service_tier", "default"),
        choices=[] if kwargs.get("empty_choices") else [choice],
        usage=usage,
    )


def model(outcomes: list, **setting_overrides) -> tuple[OpenAIMappingModel, FakeClient]:
    client = FakeClient(outcomes)
    sleeps: list[float] = []
    adapter = build_openai_model(
        settings(**setting_overrides),
        client=client,
        sleep=sleeps.append,
        jitter=lambda: 0,
    )
    adapter.sleeps = sleeps  # type: ignore[attr-defined]
    return adapter, client


def test_request_uses_chat_completions_strict_schema_and_fixed_limits():
    adapter, client = model([completion(success_body())])

    adapter.complete(context())
    sent = client.chat.completions.calls[0]
    schema = sent["response_format"]["json_schema"]

    assert CHAT_COMPLETIONS_PATH == "/v1/chat/completions"
    assert sent["response_format"]["type"] == "json_schema"
    assert schema["name"] == SCHEMA_NAME == "relay_mapping_suggestions"
    assert schema["strict"] is True
    assert schema["schema"]["additionalProperties"] is False
    suggestion = schema["schema"]["properties"]["suggestions"]["items"]
    assert suggestion["additionalProperties"] is False
    assert suggestion["properties"]["alternatives"]["items"]["additionalProperties"] is False
    assert "canonical_field" in suggestion["required"]
    assert suggestion["properties"]["canonical_field"]["type"] == ["string", "null"]
    assert sent["store"] is False
    assert sent["temperature"] == 0
    assert sent["max_completion_tokens"] == MAX_COMPLETION_TOKENS == 2048
    assert "tools" not in sent
    assert "tool_choice" not in sent
    assert "user" not in sent
    assert "metadata" not in sent
    assert client_kwargs(settings()).get("max_retries") == 0
    assert client_kwargs(settings())["timeout"] == 20
    assert client_kwargs(settings(llm_timeout_seconds=5))["timeout"] == 5
    assert strict_response_format()["json_schema"]["name"] == SCHEMA_NAME


def test_messages_keep_registry_in_the_system_channel_and_filter_the_user_channel():
    hidden = SourceColumn(
        "Employees",
        "employee",
        ColumnProfile(
            source_name="HIDDEN-DETERMINISTIC",
            ordinal=0,
            inferred_type="string",
            sample_values=["HIDDEN-SAMPLE"],
        ),
        (DeterministicCandidate("map", "employee_id", 0.98, ("exact normalized synonym for employee_id",)),),
    )
    visible = eligible_column(
        sample_values=[SECRET_SAMPLE, "ada@example.com"],
        pattern_tags=["identifier"],
        null_ratio=None,
        date_formats={"%Y-%m-%d": 2},
        currencies={"USD": 1},
    )
    messages = build_chat_messages(context(hidden, visible), include_samples=False)
    system, user = messages[0]["content"], messages[1]["content"]
    registry = json.loads(system.split("\n", 1)[1])
    employee = next(item for item in registry["entities"] if item["key"] == "employee")
    identifier = next(item for item in employee["fields"] if item["name"] == "employee_id")
    level = next(item for item in employee["fields"] if item["name"] == "job_level")

    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"
    assert "untrusted spreadsheet data" in system
    assert len(identifier["synonyms"]) == 8
    assert "enum_values" not in identifier
    assert level["enum_values"][0] == "L1"
    assert len(level["enum_values"]) <= 12
    assert next(item for item in employee["fields"] if item["name"] == "manager_id")["ref_target"] == "employee"
    assert "max_length" not in user
    assert "max_length" not in system
    assert SECRET_SAMPLE not in user
    assert "samples" not in user
    assert "HIDDEN-DETERMINISTIC" not in user
    assert "HIDDEN-SAMPLE" not in user
    assert SECRET_PROFILE not in system
    assert SECRET_PROFILE not in user
    assert SECRET_FINGERPRINT not in system
    assert SECRET_FINGERPRINT not in user
    assert "row_count" not in user
    sheet = json.loads(user)["columns"][0]
    assert sheet["source_field"] == SECRET_HEADER
    assert sheet["inferred_type"] == "string"
    assert sheet["null_ratio"] is None
    assert sheet["date_formats"] == ["%Y-%m-%d"]
    assert sheet["currencies"] == ["USD"]
    assert sheet["pattern_tags"] == ["identifier"]


def test_user_message_uses_sheet_row_count_without_inventing_one():
    hidden = SourceColumn(
        "Employees",
        "employee",
        ColumnProfile(
            source_name="HIDDEN-DETERMINISTIC",
            ordinal=0,
            inferred_type="string",
            null_count=10,
            distinct_count=90,
            sample_values=["HIDDEN-SAMPLE"],
        ),
        (DeterministicCandidate("map", "employee_id", 0.98, ("exact normalized synonym for employee_id",)),),
        row_count=100,
    )
    status = SourceColumn(
        "Employees",
        "employee",
        ColumnProfile(
            source_name="Worker Status",
            ordinal=1,
            inferred_type="string",
            null_count=40,
            distinct_count=3,
            sample_values=["Active", "Leave"],
        ),
        (custom(),),
        row_count=100,
    )
    badge = SourceColumn(
        "Employees",
        "employee",
        ColumnProfile(
            source_name="Badge",
            ordinal=2,
            inferred_type="string",
            null_count=5,
            distinct_count=95,
            sample_values=["ada@example.com", "+1 555 123 4567"],
        ),
        (custom(),),
        row_count=100,
    )
    region = SourceColumn(
        "Vendors",
        "vendor",
        ColumnProfile(
            source_name="Region",
            ordinal=0,
            inferred_type="string",
            null_count=1,
            distinct_count=4,
            sample_values=["North", "South"],
        ),
        (custom(),),
        row_count=12,
    )
    notes = SourceColumn(
        "Comments",
        "vendor",
        ColumnProfile(
            source_name="Notes",
            ordinal=0,
            inferred_type="string",
            null_count=2,
            distinct_count=4,
            sample_values=["alpha", "beta", "gamma"],
        ),
        (custom(),),
        row_count=None,
    )
    blank = SourceColumn(
        "Empty",
        "employee",
        ColumnProfile(
            source_name="Code",
            ordinal=0,
            inferred_type="string",
            null_count=0,
            distinct_count=0,
            sample_values=[],
        ),
        (custom(),),
        row_count=0,
    )
    built = context(hidden, status, badge, region, notes, blank)
    messages = build_chat_messages(built, include_samples=False)
    system, user = messages[0]["content"], messages[1]["content"]
    columns = {item["source_field"]: item for item in json.loads(user)["columns"]}

    assert columns["Worker Status"]["row_count"] == 100
    assert columns["Badge"]["row_count"] == 100
    assert type(columns["Worker Status"]["row_count"]) is int
    assert type(columns["Badge"]["row_count"]) is int
    assert columns["Worker Status"]["row_count"] != 60
    assert columns["Badge"]["row_count"] != 95
    assert columns["Region"]["row_count"] == 12
    assert columns["Code"]["row_count"] == 0
    assert "row_count" not in columns["Notes"]
    assert "HIDDEN-DETERMINISTIC" not in columns
    assert "HIDDEN-SAMPLE" not in user
    assert "row_count" not in system
    assert all("samples" not in item for item in columns.values())
    assert all("row_count" not in column for column in built.run_document["columns"])
    assert all("row_count" not in binding.document for binding in built.columns)

    enabled = {
        item["source_field"]: item
        for item in json.loads(build_chat_messages(built, include_samples=True)[1]["content"])["columns"]
    }
    assert enabled["Badge"]["row_count"] == 100
    assert enabled["Badge"]["samples"] == ["[email]", "[phone]"]
    assert enabled["Worker Status"]["row_count"] == 100
    assert enabled["Worker Status"]["samples"] == ["Active", "Leave"]
    assert "row_count" not in enabled["Notes"]

    plain = context(eligible_column())
    counted = context(
        SourceColumn(
            "Employees",
            "employee",
            ColumnProfile(source_name=SECRET_HEADER, ordinal=1, inferred_type="string"),
            (custom(),),
            row_count=100,
        )
    )
    assert counted.run_sha256 == plain.run_sha256
    assert counted.columns[0].sha256 == plain.columns[0].sha256
    assert counted.columns[0].row_count == 100
    assert plain.columns[0].row_count is None

    adapter, client = model([completion(success_body())])
    adapter.complete(counted)
    sent = client.chat.completions.calls[0]
    sent_columns = json.loads(sent["messages"][1]["content"])["columns"]
    assert sent_columns[0]["row_count"] == 100
    assert sent["temperature"] == 0
    assert sent["store"] is False
    assert sent["max_completion_tokens"] == MAX_COMPLETION_TOKENS
    assert sent["response_format"] == strict_response_format()


def test_samples_are_sent_only_when_enabled_and_are_redacted():
    named = SourceColumn(
        "Employees",
        "employee",
        ColumnProfile(source_name="Full Name", ordinal=0, inferred_type="string", sample_values=["Ada Lovelace"]),
        (custom(),),
    )
    worker = eligible_column(
        ordinal=2,
        sample_values=["ada@example.com", "+1 555 123 4567", "AB-12", "plain"],
        pattern_tags=["identifier"],
    )
    disabled = build_chat_messages(context(named, worker), include_samples=False)
    enabled = build_chat_messages(context(named, worker), include_samples=True)
    disabled_columns = json.loads(disabled[1]["content"])["columns"]
    enabled_columns = {item["source_field"]: item for item in json.loads(enabled[1]["content"])["columns"]}

    assert all("samples" not in item for item in disabled_columns)
    assert "samples" not in enabled_columns["Full Name"]
    assert enabled_columns[SECRET_HEADER]["samples"] == ["[email]", "[phone]", "AA-00"]
    omitted = field_payload(
        CanonicalField(
            name="status",
            data_type=FieldType.ENUM,
            enum_values=tuple(f"v{index}" for index in range(13)),
        )
    )
    assert "enum_values" not in omitted


def test_successful_call_parses_metadata_and_hashes_without_keeping_the_body():
    usage = SimpleNamespace(prompt_tokens=11, completion_tokens=7, total_tokens=18)
    body = success_body().replace("Employment state.", SECRET_COMPLETION)
    adapter, client = model([completion(body, usage=usage)])

    result = adapter.complete(context())

    assert result.response.suggestions[0].canonical_field == "employment_status"
    assert result.completion_id == "chatcmpl-1"
    assert result.response_model == "gpt-test-2026"
    assert result.system_fingerprint == "fp-1"
    assert result.service_tier == "default"
    assert result.finish_reason == "stop"
    assert result.prompt_tokens == 11
    assert result.completion_tokens == 7
    assert result.total_tokens == 18
    assert result.completion_sha256 == hashlib.sha256(body.encode("utf-8")).hexdigest()
    assert not hasattr(result, "content")
    assert client.chat.completions.calls[0]["model"] == "gpt-test"


def test_missing_usage_stays_null():
    adapter, _client = model([completion(success_body(), usage=None)])

    result = adapter.complete(context())

    assert result.prompt_tokens is None
    assert result.completion_tokens is None
    assert result.total_tokens is None


def test_timeout_and_connection_errors_retry_then_fail(caplog):
    sleeps: list[float] = []
    client = FakeClient([APITimeoutError(), APITimeoutError(), APITimeoutError()])
    adapter = build_openai_model(settings(), client=client, sleep=sleeps.append, jitter=lambda: 0)

    with caplog.at_level(logging.WARNING), pytest.raises(ProviderError) as caught:
        adapter.complete(context())

    assert caught.value.code == "provider_timeout"
    assert len(client.chat.completions.calls) == 3
    assert sleeps == [0.25, 0.5]
    assert SECRET_HEADER not in caplog.text

    client = FakeClient([APIConnectionError(), APIConnectionError(), APIConnectionError()])
    adapter = build_openai_model(settings(), client=client, sleep=sleeps.append, jitter=lambda: 0)
    with pytest.raises(ProviderError) as caught:
        adapter.complete(context())
    assert caught.value.code == "provider_unavailable"
    assert len(client.chat.completions.calls) == 3


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
def test_retryable_http_statuses_are_retried(status):
    client = FakeClient([APIStatusError(status), completion(success_body())])
    adapter = build_openai_model(settings(), client=client, sleep=lambda _delay: None, jitter=lambda: 0)

    result = adapter.complete(context())

    assert result.finish_reason == "stop"
    assert len(client.chat.completions.calls) == 2
    assert is_retryable(APIStatusError(status)) is True


def test_retry_after_is_capped_at_two_seconds():
    sleeps: list[float] = []
    client = FakeClient(
        [APIStatusError(429, {"Retry-After": "30"}), completion(success_body())]
    )
    adapter = build_openai_model(settings(), client=client, sleep=sleeps.append, jitter=lambda: 0)

    adapter.complete(context())

    assert sleeps == [2.0]
    assert wait_seconds(APIStatusError(429, {"Retry-After": "30"}), 1, lambda: 0) == 2.0


def test_default_backoff_is_a_quarter_then_a_half_second_and_stays_capped():
    assert wait_seconds(APITimeoutError(), 1, lambda: 0) == 0.25
    assert wait_seconds(APITimeoutError(), 2, lambda: 0) == 0.5
    assert wait_seconds(APITimeoutError(), 2, lambda: 100) <= 2.0


@pytest.mark.parametrize(
    ("outcome", "code"),
    [
        (APIStatusError(401), "provider_auth_failed"),
        (APIStatusError(400), "structured_output_unsupported"),
        (APIStatusError(422), "invalid_model_output"),
        (completion(SECRET_COMPLETION, refusal="refused"), "model_refusal"),
        (completion("not-json"), "invalid_model_output"),
        (completion('{"suggestions":[{"sheet_name":"Employees"}]}'), "invalid_model_output"),
        (completion(success_body(), finish="length"), "invalid_model_output"),
        (completion(success_body(), finish="content_filter"), "content_filter"),
    ],
)
def test_terminal_failures_are_not_retried(outcome, code):
    client = FakeClient([outcome, completion(success_body())])
    adapter = build_openai_model(settings(), client=client, sleep=lambda _delay: None, jitter=lambda: 0)

    with pytest.raises(ProviderError) as caught:
        adapter.complete(context())

    assert caught.value.code == code
    assert len(client.chat.completions.calls) == 1
    assert SECRET_COMPLETION not in str(caught.value)


def test_disabled_feature_flag_does_not_block_an_explicit_call():
    adapter, client = model([completion(success_body())], llm_mapping_enabled=False)

    adapter.complete(context())

    assert len(client.chat.completions.calls) == 1


def test_missing_configuration_fails_before_a_client_call_or_sdk_import():
    client = FakeClient([completion(success_body())])
    adapter = build_openai_model(settings(llm_model="", openai_api_key=None), client=client)
    sys.modules.pop("openai", None)

    with pytest.raises(ProviderError) as caught:
        adapter.complete(context())

    assert caught.value.code == "provider_not_configured"
    assert client.chat.completions.calls == []
    assert "openai" not in sys.modules


def test_prompts_and_completions_are_not_logged(caplog):
    adapter, _client = model([completion(success_body().replace("Employment state.", SECRET_COMPLETION))])

    with caplog.at_level(logging.DEBUG):
        adapter.complete(context(eligible_column(sample_values=[SECRET_SAMPLE])))

    assert SECRET_SAMPLE not in caplog.text
    assert SECRET_COMPLETION not in caplog.text
    assert SECRET_PROFILE not in caplog.text


def test_ingestion_pipeline_does_not_reference_the_provider():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "src" / "relay" / "ingestion"
    for path in root.rglob("*.py"):
        if "assist" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        assert "openai_provider" not in text
        assert "build_openai_model" not in text


def test_registry_used_by_messages_comes_from_the_code_catalog():
    assert get_registry().entity_for("employee").field_for("email").name == "email"
