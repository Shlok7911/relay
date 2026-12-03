"""Mapping assist service against Postgres. No live OpenAI call."""

import json
import threading
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from relay.core.config import Settings
from relay.ingestion.assist.provider import MappingCompletion, ProviderError
from relay.ingestion.assist.schema import LlmMappingResponse
from relay.ingestion.assist.service import AssistError, read_mapping_assist, request_mapping_assist
from relay.ingestion.confirmation import MappingDecision, confirm_mappings
from relay.models import (
    ColumnProfile,
    DatasetSheet,
    ImportJob,
    MappingAssistRun,
    MappingAssistSuggestion,
    UploadedDataset,
    Workspace,
)
from relay.models.enums import ImportJobStatus

SHA = "ab" * 32


class FakeModel:
    def __init__(self, outcome, delay: float = 0) -> None:
        self.outcome = outcome
        self.delay = delay
        self.calls = 0
        self.contexts = []

    def complete(self, context):
        self.calls += 1
        self.contexts.append(context)
        if self.delay:
            threading.Event().wait(self.delay)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def test_disabled_missing_locked_and_empty_do_not_call_the_provider(session: Session):
    workspace, job = _job(session, eligible=False)
    model = FakeModel(_completion("Badge", "job_title"))
    enabled = _settings(True)

    with pytest.raises(AssistError) as missing:
        request_mapping_assist(session, uuid4(), job.id, model=model, settings=enabled)
    assert missing.value.code == "import_not_found"
    assert missing.value.status_code == 404

    with pytest.raises(AssistError) as foreign:
        request_mapping_assist(session, uuid4(), job.id, model=model, settings=enabled)
    assert foreign.value.code == "import_not_found"

    with pytest.raises(AssistError) as disabled:
        request_mapping_assist(session, workspace.id, job.id, model=model, settings=_settings(False))
    assert disabled.value.code == "assist_disabled"
    job.status = ImportJobStatus.COMMITTED
    session.flush()
    with pytest.raises(AssistError) as locked:
        request_mapping_assist(session, workspace.id, job.id, model=model, settings=enabled)
    assert locked.value.code == "mapping_locked"
    job.status = ImportJobStatus.RECEIVED
    session.commit()

    empty = request_mapping_assist(session, workspace.id, job.id, model=model, settings=enabled)
    assert empty.status == "completed"
    assert empty.suggestions == ()
    assert empty.eligible_count == 0
    assert model.calls == 0
    assert session.scalar(select(func.count()).select_from(MappingAssistRun)) == 1


def test_success_fallback_reuse_and_refresh(session: Session):
    workspace, job = _job(session, eligible=True)
    model = FakeModel(_completion("Badge", "job_title", alternatives=[{"canonical_field": "department", "reason": "nearby"}]))
    enabled = _settings(True)

    created = request_mapping_assist(session, workspace.id, job.id, model=model, settings=enabled)
    assert created.status == "completed"
    assert created.reused is False
    assert created.suggestion_count == 1
    assert created.suggestions[0].canonical_field == "job_title"
    assert created.suggestions[0].review_required is True
    assert created.suggestions[0].current is True
    assert created.suggestions[0].alternatives[0]["canonical_field"] == "department"
    assert model.calls == 1
    stored = session.get(MappingAssistRun, created.run_id)
    assert stored is not None
    assert stored.completion_sha256
    assert not hasattr(stored, "content")

    again = request_mapping_assist(session, workspace.id, job.id, model=model, settings=enabled)
    assert again.reused is True
    assert again.run_id == created.run_id
    assert model.calls == 1

    failed = FakeModel(ProviderError("provider_timeout", "Mapping assistance timed out."))
    fallback = request_mapping_assist(
        session,
        workspace.id,
        job.id,
        refresh=True,
        model=failed,
        settings=enabled,
    )
    assert fallback.status == "fallback"
    assert fallback.failure_code == "provider_timeout"
    assert fallback.suggestions == ()
    current = read_mapping_assist(session, workspace.id, job.id)
    assert current.run_id == created.run_id
    assert current.status == "completed"
    assert current.suggestions[0].canonical_field == "job_title"
    assert current.latest_attempt is not None
    assert current.latest_attempt.status == "fallback"
    assert session.scalar(select(func.count()).select_from(MappingAssistSuggestion)) == 1

    refreshed = request_mapping_assist(
        session,
        workspace.id,
        job.id,
        refresh=True,
        model=FakeModel(_completion("Badge", "department")),
        settings=enabled,
    )
    assert refreshed.status == "completed"
    assert refreshed.attempt_number == created.attempt_number + 2
    assert refreshed.suggestions[0].canonical_field == "department"
    assert read_mapping_assist(session, workspace.id, job.id).run_id == refreshed.run_id


@pytest.mark.parametrize(
    "code",
    [
        "model_refusal",
        "provider_timeout",
        "provider_unavailable",
        "invalid_model_output",
        "structured_output_unsupported",
    ],
)
def test_provider_failures_persist_a_fallback_without_suggestions(session: Session, code: str):
    workspace, job = _job(session, eligible=True)
    result = request_mapping_assist(
        session,
        workspace.id,
        job.id,
        model=FakeModel(ProviderError(code, "Mapping assistance failed.")),
        settings=_settings(True),
    )

    assert result.status == "fallback"
    assert result.failure_code == code
    assert result.suggestion_count == 0
    assert session.scalar(select(func.count()).select_from(MappingAssistSuggestion)) == 0


def test_invalid_items_are_dropped_and_claims_stay_custom(session: Session):
    workspace, job = _job(session, eligible=True, identifier=True)
    response = LlmMappingResponse.model_validate(
        {
            "suggestions": [
                _wire("Badge", "job_title"),
                _wire("Employee Id", "employee_id"),
                _wire("Missing", "department"),
            ]
        }
    )
    result = request_mapping_assist(
        session,
        workspace.id,
        job.id,
        model=FakeModel(_from_response(response)),
        settings=_settings(True),
    )
    by_source = {item.source_field: item for item in result.suggestions}

    assert result.status == "completed"
    assert result.dropped_count == 2
    assert by_source["Badge"].disposition == "map"
    assert by_source["Badge"].conflicts_with is None
    assert "Employee Id" not in by_source
    rows = list(session.scalars(select(MappingAssistSuggestion)))
    assert {row.source_field for row in rows} == {"Badge"}
    assert all(row.review_required for row in rows)


def test_two_assisted_maps_of_one_field_both_remain(session: Session):
    workspace, job = _job(session, eligible=True, extra_column="Notes")
    response = LlmMappingResponse.model_validate(
        {"suggestions": [_wire("Badge", "job_title"), _wire("Notes", "job_title")]}
    )
    result = request_mapping_assist(
        session,
        workspace.id,
        job.id,
        model=FakeModel(_from_response(response)),
        settings=_settings(True),
    )
    conflicts = {item.source_field: item.conflicts_with for item in result.suggestions}

    assert conflicts["Badge"] == ("Notes",)
    assert conflicts["Notes"] == ("Badge",)
    assert all(item.disposition == "map" for item in result.suggestions)


def test_missing_model_configuration_falls_back_without_a_call(session: Session):
    workspace, job = _job(session, eligible=True)
    model = FakeModel(_completion("Badge", "job_title"))

    result = request_mapping_assist(
        session,
        workspace.id,
        job.id,
        settings=_settings(True, model=""),
    )

    assert result.status == "fallback"
    assert result.failure_code == "provider_not_configured"
    assert model.calls == 0


def test_row_count_change_reuses_the_completed_run(session: Session):
    workspace, job = _job(session, eligible=True)
    model = FakeModel(_completion("Badge", "job_title"))
    first = request_mapping_assist(session, workspace.id, job.id, model=model, settings=_settings(True))
    sheet = session.scalar(select(DatasetSheet).where(DatasetSheet.name == "Employees"))
    assert sheet is not None
    sheet.row_count = 99
    session.commit()

    second = request_mapping_assist(session, workspace.id, job.id, model=model, settings=_settings(True))

    assert second.reused is True
    assert second.run_id == first.run_id
    assert model.calls == 1


def test_stale_suggestion_confirms_as_human_and_a_current_one_as_llm(session: Session):
    workspace, job = _job(session, eligible=True, identifier=True)
    request_mapping_assist(
        session,
        workspace.id,
        job.id,
        model=FakeModel(_completion("Badge", "job_title")),
        settings=_settings(True),
    )
    confirmed = confirm_mappings(
        session,
        workspace.id,
        job.id,
        (
            MappingDecision("Employees", "Badge", "map", "job_title"),
            MappingDecision("Employees", "Employee Id", "map", "employee_id"),
        ),
        False,
    )
    origins = {item.source_field: item.origin for item in confirmed.mappings}
    assert origins["Badge"] == "llm"
    assert origins["Employee Id"] == "synonym"

    session.execute(
        update(ColumnProfile)
        .where(ColumnProfile.source_name == "Badge")
        .values(ordinal=5)
    )
    session.commit()
    again = confirm_mappings(
        session,
        workspace.id,
        job.id,
        (
            MappingDecision("Employees", "Badge", "map", "job_title"),
            MappingDecision("Employees", "Employee Id", "map", "employee_id"),
        ),
        False,
    )
    origins = {item.source_field: item.origin for item in again.mappings}
    assert origins["Badge"] == "human"


def test_commit_during_the_provider_call_does_not_persist_a_run(database):
    factory = sessionmaker(bind=database, autoflush=False, expire_on_commit=False)
    setup = factory()
    workspace, job = _job(setup, eligible=True)
    setup.commit()
    job_id = job.id
    workspace_id = workspace.id
    setup.close()

    class CommitDuringCall:
        def __init__(self, outcome) -> None:
            self.outcome = outcome
            self.calls = 0

        def complete(self, context):
            self.calls += 1
            other = factory()
            try:
                row = other.get(ImportJob, job_id)
                assert row is not None
                assert row.status == ImportJobStatus.RECEIVED
                row.status = ImportJobStatus.COMMITTED
                other.commit()
            finally:
                other.close()
            if isinstance(self.outcome, Exception):
                raise self.outcome
            return self.outcome

    for outcome in (
        _completion("Badge", "job_title"),
        ProviderError("provider_timeout", "Mapping assistance timed out."),
    ):
        local = factory()
        model = CommitDuringCall(outcome)
        try:
            row = local.get(ImportJob, job_id)
            assert row is not None
            row.status = ImportJobStatus.RECEIVED
            local.commit()
            with pytest.raises(AssistError) as caught:
                request_mapping_assist(
                    local,
                    workspace_id,
                    job_id,
                    model=model,
                    settings=_settings(True),
                )
            assert caught.value.code == "mapping_locked"
            assert model.calls == 1
            assert local.scalar(
                select(func.count()).select_from(MappingAssistRun).where(MappingAssistRun.job_id == job_id)
            ) == 0
        finally:
            local.close()


def test_refresh_false_reuses_a_completed_run_created_during_the_call(database):
    factory = sessionmaker(bind=database, autoflush=False, expire_on_commit=False)
    setup = factory()
    workspace, job = _job(setup, eligible=True)
    setup.commit()
    job_id = job.id
    workspace_id = workspace.id
    setup.close()

    class CompleteWhileWaiting:
        def __init__(self) -> None:
            self.calls = 0

        def complete(self, context):
            self.calls += 1
            other = factory()
            try:
                request_mapping_assist(
                    other,
                    workspace_id,
                    job_id,
                    model=FakeModel(_completion("Badge", "job_title")),
                    settings=_settings(True),
                )
            finally:
                other.close()
            return _completion("Badge", "job_title")

    local = factory()
    model = CompleteWhileWaiting()
    try:
        result = request_mapping_assist(
            local,
            workspace_id,
            job_id,
            refresh=False,
            model=model,
            settings=_settings(True),
        )
        assert result.reused is True
        assert result.status == "completed"
        assert model.calls == 1
        assert local.scalar(
            select(func.count()).select_from(MappingAssistRun).where(MappingAssistRun.job_id == job_id)
        ) == 1
    finally:
        local.close()


def test_custom_collision_and_alternative_do_not_establish_llm(session: Session):
    workspace, job = _job(session, eligible=True, identifier=True)
    claimed = request_mapping_assist(
        session,
        workspace.id,
        job.id,
        model=FakeModel(_completion("Badge", "employee_id")),
        settings=_settings(True),
    )
    assert claimed.suggestions[0].disposition == "custom"
    assert "canonical_field_claimed" in claimed.suggestions[0].explanation
    confirmed = confirm_mappings(
        session,
        workspace.id,
        job.id,
        (
            MappingDecision("Employees", "Badge", "map", "employee_id"),
            MappingDecision("Employees", "Employee Id", "ignore", None),
        ),
        False,
    )
    origins = {item.source_field: item.origin for item in confirmed.mappings}
    assert origins["Badge"] == "human"

    workspace, job = _job(session, eligible=True, identifier=True)
    request_mapping_assist(
        session,
        workspace.id,
        job.id,
        model=FakeModel(
            _completion(
                "Badge",
                "job_title",
                alternatives=[{"canonical_field": "department", "reason": "nearby"}],
            )
        ),
        settings=_settings(True),
    )
    alternative = confirm_mappings(
        session,
        workspace.id,
        job.id,
        (
            MappingDecision("Employees", "Badge", "map", "department"),
            MappingDecision("Employees", "Employee Id", "map", "employee_id"),
        ),
        False,
    )
    origins = {item.source_field: item.origin for item in alternative.mappings}
    assert origins["Badge"] == "human"
    assert origins["Employee Id"] == "synonym"


def test_sheet_name_limits_the_run_and_stays_current_for_that_sheet(session: Session):
    workspace, job = _job(session, eligible=True, identifier=True)
    contracts = DatasetSheet(
        dataset=job.dataset,
        name="Contracts",
        row_count=2,
        column_count=1,
        header_row=0,
        classified_entity="employee",
        classification_rank=0.9,
    )
    code = _column("Badge Code", 0, "string")
    code.sheet = contracts
    session.add(contracts)
    session.commit()
    session.expire_all()

    employees = FakeModel(_completion("Badge", "job_title"))
    first = request_mapping_assist(
        session,
        workspace.id,
        job.id,
        sheet_name="Employees",
        model=employees,
        settings=_settings(True),
    )
    assert employees.calls == 1
    assert {column.document["sheet_name"] for column in employees.contexts[0].columns} == {"Employees"}
    stored = session.get(MappingAssistRun, first.run_id)
    assert stored is not None
    assert {column["sheet_name"] for column in stored.context_document["columns"]} == {"Employees"}
    again = request_mapping_assist(
        session,
        workspace.id,
        job.id,
        sheet_name="Employees",
        model=employees,
        settings=_settings(True),
    )
    assert again.reused is True
    assert again.current is True
    assert employees.calls == 1

    current = read_mapping_assist(session, workspace.id, job.id)
    assert current.run_id == first.run_id
    assert current.current is True
    assert current.suggestions[0].current is True

    notes = _column("Notes", 2, "string")
    notes.sheet = session.scalar(select(DatasetSheet).where(DatasetSheet.name == "Employees"))
    session.add(notes)
    session.commit()
    session.expire_all()
    stale = read_mapping_assist(session, workspace.id, job.id)
    assert stale.current is False
    assert stale.suggestions[0].source_field == "Badge"
    assert stale.suggestions[0].current is False

    contracts_model = FakeModel(_completion("Badge Code", "department", sheet="Contracts"))
    other = request_mapping_assist(
        session,
        workspace.id,
        job.id,
        sheet_name="Contracts",
        model=contracts_model,
        settings=_settings(True),
    )
    assert other.reused is False
    assert other.run_id != first.run_id
    assert contracts_model.calls == 1
    assert {column.document["sheet_name"] for column in contracts_model.contexts[0].columns} == {"Contracts"}

    with pytest.raises(AssistError) as missing_sheet:
        request_mapping_assist(
            session,
            workspace.id,
            job.id,
            sheet_name="Missing",
            model=employees,
            settings=_settings(True),
        )
    assert missing_sheet.value.code == "invalid_mapping"
    assert missing_sheet.value.status_code == 422
    assert employees.calls == 1


def test_concurrent_refresh_allocates_distinct_attempts(database):
    factory = sessionmaker(bind=database, autoflush=False, expire_on_commit=False)
    setup = factory()
    workspace, job = _job(setup, eligible=True)
    setup.commit()
    job_id = job.id
    workspace_id = workspace.id
    setup.close()
    barrier = threading.Barrier(2)
    results: list = []
    errors: list = []

    def worker() -> None:
        local = factory()
        try:
            barrier.wait(timeout=5)
            results.append(
                request_mapping_assist(
                    local,
                    workspace_id,
                    job_id,
                    refresh=True,
                    model=FakeModel(_completion("Badge", "job_title"), delay=0.05),
                    settings=_settings(True),
                )
            )
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)
        finally:
            local.close()

    threads = [threading.Thread(target=worker), threading.Thread(target=worker)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    attempts = sorted(result.attempt_number for result in results)
    assert attempts == [1, 2]
    check = factory()
    try:
        count = check.scalar(
            select(func.count()).select_from(MappingAssistRun).where(MappingAssistRun.job_id == job_id)
        )
        assert count == 2
    finally:
        check.close()


def _settings(enabled: bool, model: str = "gpt-test") -> Settings:
    return Settings(
        _env_file=None,
        llm_mapping_enabled=enabled,
        llm_model=model,
        openai_api_key="test-key" if model else None,
        llm_prompt_version="m8.1",
    )


def _completion(
    source: str,
    field: str,
    alternatives: list | None = None,
    *,
    sheet: str = "Employees",
) -> MappingCompletion:
    body = {"suggestions": [_wire(source, field, alternatives or [], sheet)]}
    response = LlmMappingResponse.model_validate(body)
    return _from_response(response)


def _from_response(response: LlmMappingResponse) -> MappingCompletion:
    content = json.dumps({"suggestions": [item.model_dump() for item in response.suggestions]})
    import hashlib

    return MappingCompletion(
        response=response,
        completion_id="chatcmpl-test",
        response_model="gpt-test",
        system_fingerprint="fp",
        service_tier="default",
        finish_reason="stop",
        prompt_tokens=3,
        completion_tokens=4,
        total_tokens=7,
        completion_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
    )


def _wire(source: str, field: str | None, alternatives: list | None = None, sheet: str = "Employees") -> dict:
    return {
        "sheet_name": sheet,
        "source_field": source,
        "canonical_field": field,
        "suggestion_type": "map" if field else "none",
        "model_confidence": 0.8,
        "explanation": "Proposed from the header.",
        "evidence": [],
        "alternatives": alternatives or [],
        "review_required": True,
    }


def _job(session: Session, *, eligible: bool, identifier: bool = False, extra_column: str | None = None):
    workspace = Workspace(name="Acme", slug=f"acme-{uuid4().hex[:8]}")
    job = ImportJob(
        workspace=workspace,
        status=ImportJobStatus.RECEIVED,
        filename="staff.csv",
        sha256=SHA,
    )
    dataset = UploadedDataset(
        job=job,
        storage_key=f"uploads/{uuid4().hex}.csv",
        media_type="text/csv",
        size=20,
        checksum=SHA,
    )
    columns = []
    if eligible or extra_column or identifier:
        columns.append(_column("Badge", 0, "string"))
    if identifier or not eligible:
        columns.append(_column("Employee Id", 1 if columns else 0, "string"))
    if extra_column:
        columns.append(_column(extra_column, len(columns), "string"))
    if not columns:
        columns.append(_column("Employee Id", 0, "string"))
    sheet = DatasetSheet(
        dataset=dataset,
        name="Employees",
        row_count=4,
        column_count=len(columns),
        header_row=0,
        classified_entity="employee",
        classification_rank=0.9,
    )
    for column in columns:
        column.sheet = sheet
    session.add(workspace)
    session.add(job)
    session.flush()
    session.commit()
    return workspace, job


def _column(name: str, ordinal: int, inferred: str) -> ColumnProfile:
    return ColumnProfile(
        source_name=name,
        ordinal=ordinal,
        inferred_type=inferred,
        null_count=0,
        null_ratio=0.0,
        distinct_count=2,
        distinct_ratio=1.0,
        date_formats={},
        currencies={},
        sample_values=[],
        pattern_tags=[],
    )
