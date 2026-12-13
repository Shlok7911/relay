"""Assist freshness, reuse, and origin rules. No database and no provider call."""

from pathlib import Path
from uuid import uuid4

from relay.ingestion.assist.fingerprint import ProfileHandoff
from relay.ingestion.assist.context import SourceColumn, build_assist_context
from relay.ingestion.assist.policy import DeterministicCandidate, MappingDecision
from relay.ingestion.assist.service import (
    StoredAssistRun,
    StoredSuggestion,
    build_job_context,
    can_reuse,
    choose_origin,
    establishes_llm,
)
from relay.schemas.mapping import ColumnProfile as ProfiledColumn
from relay.models import ColumnProfile, DatasetSheet, ImportJob, UploadedDataset
from relay.models.enums import ImportJobStatus
from relay.registry.catalog import SCHEMA_VERSION


def test_origin_order_keeps_profile_and_synonym_ahead_of_llm():
    assert choose_origin(profile_match=True, highest_deterministic=True, other_deterministic=True, llm=True) == "profile"
    assert choose_origin(profile_match=False, highest_deterministic=True, other_deterministic=True, llm=True) == "synonym"
    assert choose_origin(profile_match=False, highest_deterministic=False, other_deterministic=True, llm=True) == "human"
    assert choose_origin(profile_match=False, highest_deterministic=False, other_deterministic=False, llm=True) == "llm"
    assert choose_origin(profile_match=False, highest_deterministic=False, other_deterministic=False, llm=False) == "human"


def test_row_count_alone_does_not_change_the_context_hash():
    first = build_job_context(_job(row_count=4))
    second = build_job_context(_job(row_count=40))

    assert first.run_sha256 == second.run_sha256
    assert first.columns[0].row_count == 4
    assert second.columns[0].row_count == 40
    assert "row_count" not in first.run_document["columns"][0]


def test_freshness_tracks_structure_schema_profile_and_column_decisions():
    baseline = build_job_context(_job())
    assert build_job_context(_job()).run_sha256 == baseline.run_sha256
    assert build_job_context(_job(header="Badge Code")).run_sha256 != baseline.run_sha256
    changed_schema = build_assist_context(
        schema_version="9.9.9",
        structural_fingerprint=baseline.run_document["structural_fingerprint"],
        saved_profile_id=None,
        saved_profile_version=None,
        columns=(),
    )
    assert changed_schema.run_document["schema_version"] == "9.9.9"
    assert changed_schema.run_sha256 != build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint=baseline.run_document["structural_fingerprint"],
        saved_profile_id=None,
        saved_profile_version=None,
        columns=(),
    ).run_sha256
    assert build_job_context(_job(inferred_type="date")).columns[0].sha256 != baseline.columns[0].sha256
    assert build_job_context(_job(entity="vendor")).columns[0].sha256 != baseline.columns[0].sha256
    identifier = build_job_context(_job(header="Employee Id"))
    assert identifier.columns[0].document["deterministic_field"] == "employee_id"
    assert identifier.columns[0].sha256 != baseline.columns[0].sha256
    fingerprint = baseline.run_document["structural_fingerprint"]
    without_profile = build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint=fingerprint,
        saved_profile_id=None,
        saved_profile_version=None,
        columns=(),
    )
    with_profile = build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint=fingerprint,
        saved_profile_id=str(uuid4()),
        saved_profile_version=2,
        columns=(),
    )
    assert with_profile.run_sha256 != without_profile.run_sha256


def test_current_primary_establishes_llm_and_stale_or_alternative_does_not():
    context = build_job_context(_job())
    binding = context.columns[0]
    run = _run(context, binding.document["source_field"], "job_title", disposition="map")
    handoff = _inert()

    assert establishes_llm(
        context=context,
        runs=(run,),
        handoff_for_run=lambda _run: handoff,
        sheet_name="Employees",
        source_field="Badge",
        disposition="map",
        canonical_field="job_title",
        previous_origin=None,
        previous_same_decision=False,
    )
    assert not establishes_llm(
        context=context,
        runs=(run,),
        handoff_for_run=lambda _run: handoff,
        sheet_name="Employees",
        source_field="Badge",
        disposition="map",
        canonical_field="department",
        previous_origin=None,
        previous_same_decision=False,
    )
    changed = build_job_context(_job(inferred_type="date"))
    assert not establishes_llm(
        context=changed,
        runs=(run,),
        handoff_for_run=lambda _run: handoff,
        sheet_name="Employees",
        source_field="Badge",
        disposition="map",
        canonical_field="job_title",
        previous_origin="llm",
        previous_same_decision=True,
    )


def test_later_completed_run_supersedes_only_when_the_column_stays_eligible():
    context = build_job_context(_job())
    binding = context.columns[0]
    older = _run(context, "Badge", "job_title", attempt=1)
    later = _run(context, "Badge", "department", attempt=2)
    untouched = StoredAssistRun(
        id=uuid4(),
        attempt_number=2,
        status="completed",
        failure_code=None,
        context_document={"v": 1, "columns": []},
        context_sha256="ab" * 32,
        schema_version=SCHEMA_VERSION,
        prompt_version="m8.1",
        eligible_count=0,
        suggestion_count=0,
        dropped_count=0,
        suggestions=(),
    )
    handoff = _inert()
    kwargs = dict(
        context=context,
        handoff_for_run=lambda _run: handoff,
        sheet_name="Employees",
        source_field="Badge",
        disposition="map",
        canonical_field="job_title",
        previous_origin="llm",
        previous_same_decision=True,
    )

    assert not establishes_llm(runs=(older, later), **kwargs)
    assert establishes_llm(runs=(older, untouched), **kwargs)
    fallback = StoredAssistRun(
        id=uuid4(),
        attempt_number=3,
        status="fallback",
        failure_code="provider_timeout",
        context_document=context.run_document,
        context_sha256=context.run_sha256,
        schema_version=SCHEMA_VERSION,
        prompt_version="m8.1",
        eligible_count=1,
        suggestion_count=0,
        dropped_count=0,
        suggestions=(),
    )
    assert establishes_llm(runs=(older, fallback), **kwargs)
    assert not can_reuse(fallback, context, "m8.1")
    assert can_reuse(older, context, "m8.1")
    assert not can_reuse(older, context, "m8.2")


def test_profile_handoff_and_exact_confirmation_keep_llm_origin():
    profile_id = str(uuid4())
    open_column = _source()
    confirmed_column = _source(draft=MappingDecision("draft", "map", "job_title"))
    stored = build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint="ab" * 32,
        saved_profile_id=profile_id,
        saved_profile_version=3,
        columns=(open_column,),
    )
    drafted = build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint="ab" * 32,
        saved_profile_id=None,
        saved_profile_version=None,
        columns=(confirmed_column,),
    )
    run = _run(stored, "Badge", "job_title")
    handoff = ProfileHandoff(
        job_id="job",
        workspace_id="workspace",
        attached_profile_id=str(uuid4()),
        attached_status="draft",
        attached_name="job:job",
        attached_workspace_id="workspace",
        verified_profile_id=profile_id,
        verified_profile_version=3,
        verified_workspace_id="workspace",
        stored_profile_is_active=True,
    )

    assert establishes_llm(
        context=drafted,
        runs=(run,),
        handoff_for_run=lambda _item: handoff,
        sheet_name="Employees",
        source_field="Badge",
        disposition="map",
        canonical_field="job_title",
        previous_origin="llm",
        previous_same_decision=True,
    )
    wrong_field = establishes_llm(
        context=drafted,
        runs=(run,),
        handoff_for_run=lambda _item: handoff,
        sheet_name="Employees",
        source_field="Badge",
        disposition="map",
        canonical_field="department",
        previous_origin="llm",
        previous_same_decision=False,
    )
    assert wrong_field is False


def _source(draft: MappingDecision | None = None) -> SourceColumn:
    return SourceColumn(
        "Employees",
        "employee",
        ProfiledColumn(source_name="Badge", ordinal=0, inferred_type="string"),
        (DeterministicCandidate("custom", None, 0.2, ("no canonical synonym",)),),
        draft,
    )


def test_claimed_custom_suggestion_does_not_establish_llm():
    context = build_job_context(_job())
    claimed = _run(context, "Badge", "employee_id", disposition="custom")

    assert not establishes_llm(
        context=context,
        runs=(claimed,),
        handoff_for_run=lambda _run: _inert(),
        sheet_name="Employees",
        source_field="Badge",
        disposition="map",
        canonical_field="employee_id",
        previous_origin=None,
        previous_same_decision=False,
    )


def test_only_the_assist_service_invokes_the_provider():
    root = Path(__file__).resolve().parents[2] / "src" / "relay"
    callers = []
    adapters = []
    for path in root.rglob("*.py"):
        if "assist" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(root).as_posix()
        if "request_mapping_assist" in text or "read_mapping_assist" in text:
            callers.append(relative)
        if "build_openai_model" in text or "import openai" in text or "from openai" in text:
            adapters.append(relative)
    assert callers == ["api/routes/imports.py"]
    assert sorted(adapters) == ["knowledge/chat.py", "knowledge/embeddings.py"]
    service = (root / "ingestion" / "assist" / "service.py").read_text(encoding="utf-8")
    assert "active.complete(context)" in service


def _job(
    *,
    row_count: int = 4,
    header: str = "Badge",
    inferred_type: str = "string",
    entity: str = "employee",
) -> ImportJob:
    job = ImportJob(
        id=uuid4(),
        workspace_id=uuid4(),
        status=ImportJobStatus.RECEIVED,
        filename="staff.csv",
        sha256="ab" * 32,
    )
    dataset = UploadedDataset(
        id=uuid4(),
        job=job,
        storage_key="memory/upload.csv",
        media_type="text/csv",
        size=8,
        checksum="ab" * 32,
    )
    sheet = DatasetSheet(
        id=uuid4(),
        dataset=dataset,
        name="Employees",
        row_count=row_count,
        column_count=1,
        header_row=0,
        classified_entity=entity,
        classification_rank=0.9,
    )
    column = ColumnProfile(
        id=uuid4(),
        sheet=sheet,
        source_name=header,
        ordinal=0,
        inferred_type=inferred_type,
        null_count=0,
        null_ratio=0.0,
        distinct_count=1,
        distinct_ratio=1.0,
        date_formats={},
        currencies={},
        sample_values=[],
        pattern_tags=[],
    )
    job.dataset = dataset
    dataset.sheets = [sheet]
    sheet.column_profiles = [column]
    sheet.outgoing_candidates = []
    job.mapping_profile = None
    return job


def _run(context, source_field: str, canonical_field: str, *, attempt: int = 1, disposition: str = "map") -> StoredAssistRun:
    binding = context.binding("Employees", source_field)
    assert binding is not None
    suggestion = StoredSuggestion(
        sheet_name="Employees",
        source_field=source_field,
        canonical_entity="employee",
        canonical_field=canonical_field,
        suggestion_kind="map",
        disposition=disposition,
        relay_rank=0.72,
        model_confidence=0.8,
        review_required=True,
        type_fit="compatible",
        explanation=("title",),
        alternatives=(),
        conflicts_with=None,
        column_context_sha256=binding.sha256,
    )
    return StoredAssistRun(
        id=uuid4(),
        attempt_number=attempt,
        status="completed",
        failure_code=None,
        context_document=context.run_document,
        context_sha256=context.run_sha256,
        schema_version=SCHEMA_VERSION,
        prompt_version="m8.1",
        eligible_count=1,
        suggestion_count=1,
        dropped_count=0,
        suggestions=(suggestion,),
    )


def _inert() -> ProfileHandoff:
    return ProfileHandoff(
        job_id="job",
        workspace_id="workspace",
        attached_profile_id=None,
        attached_status=None,
        attached_name=None,
        attached_workspace_id=None,
        verified_profile_id=None,
        verified_profile_version=None,
        verified_workspace_id=None,
        stored_profile_is_active=False,
    )
