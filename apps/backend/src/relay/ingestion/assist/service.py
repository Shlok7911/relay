"""Explicit mapping-assist runs.

Upload, confirmation, resolution, preview, and commit do not call this module.
The provider is invoked only from ``request_mapping_assist``, and only after
the job, flag, eligibility, and reuse checks pass.

The job row is locked while a run is read or inserted. That lock is released
before a provider call so a network wait does not hold a database transaction.
The insert locks the job again, reuses a completed run that appeared during
the call when ``refresh`` is false, and allocates the attempt number under
that lock. ``(job_id, attempt_number)`` is the database backstop.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from relay.core.config import Settings, get_settings
from relay.core.logging import get_logger
from relay.ingestion.assist.context import AssistContext, SourceColumn, build_assist_context
from relay.ingestion.assist.fingerprint import (
    PrimarySuggestion,
    ProfileHandoff,
    build_run_context,
    column_context_from_run,
    column_context_matches,
    run_context_sha256,
)
from relay.ingestion.assist.policy import MappingDecision, candidate_from_suggestion
from relay.ingestion.assist.provider import MappingCompletion, MappingModel, ProviderError
from relay.ingestion.assist.validate import ValidatedProposal, validate_suggestions
from relay.ingestion.confirmation import (
    _fingerprint,
    _load_job,
    _sheet_profiles,
    _sheets,
    _text,
)
from relay.ingestion.mapping.engine import suggest_mappings
from relay.models import ImportJob, MappingAssistRun, MappingAssistSuggestion, MappingProfile
from relay.models.enums import AssistRunStatus, ImportJobStatus, MappingProfileStatus
from relay.registry.catalog import SCHEMA_VERSION, get_registry

logger = get_logger(__name__)

PROVIDER_NAME = "openai"
_LOCKED = frozenset({ImportJobStatus.COMMITTING.value, ImportJobStatus.COMMITTED.value})
_ATTEMPT_CONSTRAINT = "uq_mapping_assist_runs_job_attempt"


class AssistError(Exception):
    """A rejected assist request. The provider was not called."""

    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        self.code = code
        self.status_code = status_code
        super().__init__(message)


@dataclass(frozen=True)
class StoredSuggestion:
    sheet_name: str
    source_field: str
    canonical_entity: str
    canonical_field: str
    suggestion_kind: str
    disposition: str
    relay_rank: float
    model_confidence: float
    review_required: bool
    type_fit: str
    explanation: tuple[str, ...]
    alternatives: tuple[dict[str, str], ...]
    conflicts_with: tuple[str, ...] | None
    column_context_sha256: str


@dataclass(frozen=True)
class StoredAssistRun:
    id: UUID
    attempt_number: int
    status: str
    failure_code: str | None
    context_document: dict
    context_sha256: str
    schema_version: str
    prompt_version: str
    eligible_count: int
    suggestion_count: int
    dropped_count: int
    suggestions: tuple[StoredSuggestion, ...]
    provider: str = PROVIDER_NAME
    model: str = ""


@dataclass(frozen=True)
class LatestAttempt:
    attempt_number: int
    status: str
    failure_code: str | None


@dataclass(frozen=True)
class AssistSuggestion:
    sheet_name: str
    source_field: str
    canonical_entity: str
    canonical_field: str
    suggestion_kind: str
    disposition: str
    relay_rank: float
    model_confidence: float
    review_required: bool
    type_fit: str
    explanation: tuple[str, ...]
    alternatives: tuple[dict[str, str], ...]
    conflicts_with: tuple[str, ...] | None
    column_context_sha256: str
    current: bool


@dataclass(frozen=True)
class AssistResult:
    run_id: UUID
    job_id: UUID
    workspace_id: UUID
    attempt_number: int
    status: str
    failure_code: str | None
    context_sha256: str
    schema_version: str
    prompt_version: str
    eligible_count: int
    suggestion_count: int
    dropped_count: int
    reused: bool
    suggestions: tuple[AssistSuggestion, ...]
    latest_attempt: LatestAttempt | None
    current: bool
    structural_fingerprint: str
    saved_profile_id: UUID | None
    saved_profile_version: int | None
    provider: str
    model: str


@dataclass(frozen=True)
class ConfirmationProvenance:
    context: AssistContext
    runs: tuple[StoredAssistRun, ...]
    handoffs: dict[int, ProfileHandoff]


def request_mapping_assist(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    *,
    refresh: bool = False,
    sheet_name: str | None = None,
    model: MappingModel | None = None,
    settings: Settings | None = None,
) -> AssistResult:
    """Run mapping assistance once, or reuse the current completed run.

    ``sheet_name`` limits the stored context and the provider request to one
    sheet. The run hash then covers that sheet, so another sheet is a
    different run. Omitting it assists every sheet on the job.
    """

    active = settings if settings is not None else get_settings()
    scope = sheet_name.strip() if isinstance(sheet_name, str) and sheet_name.strip() else None

    def scoped(current_job: ImportJob) -> AssistContext:
        return build_job_context(current_job, sheet_name=scope)

    try:
        job = _locked_job(session, workspace_id, job_id)
        if not active.llm_mapping_enabled:
            raise AssistError("assist_disabled", "Mapping assistance is disabled.", 409)
        if scope is not None and scope not in {item.name for item in _sheets(job)}:
            raise AssistError(
                "invalid_mapping",
                f"Sheet {scope!r} is not in the import.",
                422,
            )
        context = scoped(job)
        eligible = _eligible_count(context)
        if eligible == 0:
            stored = _insert_completed(
                session,
                job,
                context,
                active,
                proposals=(),
                dropped=0,
                completion=None,
                explanations={},
            )
            result = _view_stored(session, job, stored, context, reused=False)
            session.commit()
            return result
        reused = None if refresh else _reusable_run(session, job.id, context, active.llm_prompt_version)
        if reused is not None:
            result = _view_stored(session, job, _materialize(session, reused), context, reused=True)
            session.commit()
            return result
        if model is None and (not active.openai_api_key or not active.llm_model.strip()):
            stored = _insert_fallback(session, job, context, active, "provider_not_configured", None)
            result = _view_stored(session, job, stored, context, reused=False)
            session.commit()
            _log_fallback(job.id, "provider_not_configured", eligible, 0)
            return result
    except AssistError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    session.commit()
    completion, failure = _invoke(model, active, context)
    try:
        job = _locked_job(session, workspace_id, job_id)
        if failure is None and not refresh:
            existing = _reusable_run(session, job.id, context, active.llm_prompt_version)
            if existing is not None:
                result = _view_stored(
                    session,
                    job,
                    _materialize(session, existing),
                    scoped(job),
                    reused=True,
                )
                session.commit()
                return result
        if failure is not None:
            stored = _insert_fallback(session, job, context, active, failure, None)
            result = _view_stored(session, job, stored, context, reused=False)
            session.commit()
            _log_fallback(job.id, failure, _eligible_count(context), 0)
            return result
        assert completion is not None
        validated = validate_suggestions(completion.response, current=context)
        explanations = {
            (item.sheet_name, item.source_field): item.explanation
            for item in completion.response.suggestions
        }
        _require_registry(validated.proposals)
        stored = _insert_completed(
            session,
            job,
            context,
            active,
            proposals=validated.proposals,
            dropped=len(validated.rejected),
            completion=completion,
            explanations=explanations,
        )
        result = _view_stored(session, job, stored, scoped(job), reused=False)
        session.commit()
        return result
    except AssistError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise


def read_mapping_assist(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
) -> AssistResult:
    """Return the current completed run. This does not call a provider."""

    job = _load_job(session, job_id, lock=False)
    _require_workspace(job, workspace_id)
    assert job is not None
    runs = load_stored_runs(session, job.id, job.workspace_id)
    completed = [run for run in runs if run.status == AssistRunStatus.COMPLETED.value]
    if not runs:
        raise AssistError("assist_not_found", "This import has no mapping assistance.", 404)
    context = build_job_context(job)
    if not completed:
        latest = max(runs, key=lambda run: run.attempt_number)
        return _view_stored(session, job, latest, context, reused=False)
    provenance = max(completed, key=lambda run: run.attempt_number)
    newest = max(runs, key=lambda run: run.attempt_number)
    latest_attempt = None
    if newest.attempt_number > provenance.attempt_number and newest.status == AssistRunStatus.FALLBACK.value:
        latest_attempt = LatestAttempt(newest.attempt_number, newest.status, newest.failure_code)
    suggestions = _current_suggestions(session, job, provenance, context)
    return _assist_result(
        job,
        provenance,
        context,
        reused=False,
        suggestions=suggestions,
        latest_attempt=latest_attempt,
    )


def ensure_assist_readable(
    session: Session,
    workspace_id: UUID,
    job_id: UUID,
    settings: Settings | None = None,
) -> None:
    """Reject a read the API must not serve.

    This checks the same job, lock, and flag rules as a request. It does not
    lock the row, call a provider, or insert a run.
    """

    active = settings if settings is not None else get_settings()
    job = _load_job(session, job_id, lock=False)
    _require_workspace(job, workspace_id)
    assert job is not None
    if _text(job.status) in _LOCKED:
        raise AssistError(
            "mapping_locked",
            "This import can no longer accept mapping assistance.",
            409,
        )
    if not active.llm_mapping_enabled:
        raise AssistError("assist_disabled", "Mapping assistance is disabled.", 409)


def load_confirmation_provenance(session: Session, job: ImportJob) -> ConfirmationProvenance:
    """Load assist state from the job as it stands before a confirmation write."""

    context = build_job_context(job)
    runs = load_stored_runs(session, job.id, job.workspace_id)
    handoffs = {run.attempt_number: handoff_for(session, job, run) for run in runs}
    return ConfirmationProvenance(context, runs, handoffs)


def build_job_context(job: ImportJob, *, sheet_name: str | None = None) -> AssistContext:
    """Build the hashed assist context from persisted sheets and decisions.

    ``sheet_name`` keeps one sheet. The column documents themselves do not
    change; the run document simply omits the other sheets.
    """

    profiles = _sheet_profiles(_sheets(job))
    if sheet_name is not None:
        profiles = [profile for profile in profiles if profile.sheet_name == sheet_name]
    attached = job.mapping_profile
    draft: dict[tuple[str, str], MappingDecision] = {}
    saved: dict[tuple[str, str], MappingDecision] = {}
    saved_id: str | None = None
    saved_version: int | None = None
    if attached is not None and attached.workspace_id == job.workspace_id:
        if _text(attached.status) == MappingProfileStatus.DRAFT.value:
            draft = _decision_map(attached, "draft")
        elif _text(attached.status) == MappingProfileStatus.ACTIVE.value:
            saved = _decision_map(attached, "saved_profile")
            saved_id = str(attached.id)
            saved_version = attached.version
    columns: list[SourceColumn] = []
    for profile in profiles:
        suggestions = suggest_mappings(profile)
        for column in profile.columns:
            own = tuple(
                candidate_from_suggestion(suggestion)
                for suggestion in suggestions
                if suggestion.source_field == column.source_name
            )
            key = (profile.sheet_name, column.source_name)
            columns.append(
                SourceColumn(
                    profile.sheet_name,
                    profile.classified_entity,
                    column,
                    own,
                    draft.get(key),
                    saved.get(key),
                    profile.row_count,
                )
            )
    return build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint=_fingerprint(_sheets(job)),
        saved_profile_id=saved_id,
        saved_profile_version=saved_version,
        columns=columns,
    )


def load_stored_runs(session: Session, job_id: UUID, workspace_id: UUID) -> tuple[StoredAssistRun, ...]:
    rows = list(
        session.scalars(
            select(MappingAssistRun)
            .where(
                MappingAssistRun.job_id == job_id,
                MappingAssistRun.workspace_id == workspace_id,
            )
            .order_by(MappingAssistRun.attempt_number)
        ).all()
    )
    if not rows:
        return ()
    suggestions = list(
        session.scalars(
            select(MappingAssistSuggestion).where(
                MappingAssistSuggestion.job_id == job_id,
                MappingAssistSuggestion.workspace_id == workspace_id,
            )
        ).all()
    )
    grouped: dict[UUID, list[MappingAssistSuggestion]] = {}
    for suggestion in suggestions:
        grouped.setdefault(suggestion.run_id, []).append(suggestion)
    return tuple(_stored_from(row, grouped.get(row.id, ())) for row in rows)


def handoff_for(session: Session, job: ImportJob, run: StoredAssistRun) -> ProfileHandoff:
    saved = run.context_document.get("saved_profile")
    stored_id = UUID(str(saved["id"])) if saved else None
    stored_version = int(saved["version"]) if saved else None
    attached = job.mapping_profile
    if attached is not None and attached.workspace_id != job.workspace_id:
        attached = None
    active = None
    if stored_id is not None:
        active = session.scalar(
            select(MappingProfile).where(
                MappingProfile.id == stored_id,
                MappingProfile.version == stored_version,
                MappingProfile.workspace_id == job.workspace_id,
                MappingProfile.status == MappingProfileStatus.ACTIVE,
            )
        )
    return ProfileHandoff(
        job_id=str(job.id),
        workspace_id=str(job.workspace_id),
        attached_profile_id=str(attached.id) if attached is not None else None,
        attached_status=_text(attached.status) if attached is not None else None,
        attached_name=attached.name if attached is not None else None,
        attached_workspace_id=str(attached.workspace_id) if attached is not None else None,
        verified_profile_id=str(active.id) if active is not None else None,
        verified_profile_version=active.version if active is not None else None,
        verified_workspace_id=str(active.workspace_id) if active is not None else None,
        stored_profile_is_active=active is not None,
    )


def establishes_llm(
    *,
    context: AssistContext,
    runs: Sequence[StoredAssistRun],
    handoff_for_run: Callable[[StoredAssistRun], ProfileHandoff],
    sheet_name: str,
    source_field: str,
    disposition: str,
    canonical_field: str | None,
    previous_origin: str | None,
    previous_same_decision: bool,
) -> bool:
    """Return whether this pre-write decision may be stored as ``origin=llm``."""

    completed = [run for run in runs if run.status == AssistRunStatus.COMPLETED.value]
    if not completed or disposition != "map" or not canonical_field:
        return False
    provenance = max(completed, key=lambda run: run.attempt_number)
    if _run_establishes(provenance, completed, context, handoff_for_run, sheet_name, source_field, disposition, canonical_field):
        return True
    if previous_origin != "llm" or not previous_same_decision:
        return False
    for run in sorted(completed, key=lambda item: item.attempt_number, reverse=True):
        if _column_superseded(run, completed, sheet_name, source_field):
            continue
        suggestion = _primary(run, sheet_name, source_field)
        if suggestion is None or suggestion.disposition != "map":
            continue
        if suggestion.canonical_field != canonical_field:
            continue
        if _suggestion_current(run, suggestion, context, handoff_for_run(run)):
            return True
    return False


def choose_origin(
    *,
    profile_match: bool,
    highest_deterministic: bool,
    other_deterministic: bool,
    llm: bool,
) -> str:
    """Apply the approved origin order. Later steps do not outrank earlier ones."""

    if profile_match:
        return "profile"
    if highest_deterministic:
        return "synonym"
    if other_deterministic:
        return "human"
    if llm:
        return "llm"
    return "human"


def can_reuse(run: StoredAssistRun, context: AssistContext, prompt_version: str) -> bool:
    if run.status != AssistRunStatus.COMPLETED.value:
        return False
    return (
        run.context_sha256 == context.run_sha256
        and run.prompt_version == prompt_version
        and run.schema_version == context.run_document["schema_version"]
        and run.context_document.get("schema_version") == context.run_document["schema_version"]
    )


def column_is_current(
    run: StoredAssistRun,
    suggestion: StoredSuggestion,
    context: AssistContext,
    handoff: ProfileHandoff,
) -> bool:
    return _suggestion_current(run, suggestion, context, handoff)


def _invoke(
    model: MappingModel | None,
    settings: Settings,
    context: AssistContext,
) -> tuple[MappingCompletion | None, str | None]:
    active = model if model is not None else _live_model(settings)
    try:
        return active.complete(context), None
    except ProviderError as exc:
        return None, exc.code


def _live_model(settings: Settings) -> MappingModel:
    from relay.ingestion.assist.openai_provider import build_openai_model

    return build_openai_model(settings)


def _locked_job(session: Session, workspace_id: UUID, job_id: UUID) -> ImportJob:
    cached = session.get(ImportJob, job_id)
    if cached is not None:
        session.expire(cached)
    job = _load_job(session, job_id, lock=True)
    _require_workspace(job, workspace_id)
    assert job is not None
    if _text(job.status) in _LOCKED:
        raise AssistError(
            "mapping_locked",
            "This import can no longer accept mapping assistance.",
            409,
        )
    return job


def _require_workspace(job: ImportJob | None, workspace_id: UUID) -> None:
    if job is None or job.workspace_id != workspace_id:
        raise AssistError("import_not_found", "Import job does not exist.", 404)


def _reusable_run(
    session: Session,
    job_id: UUID,
    context: AssistContext,
    prompt_version: str,
) -> MappingAssistRun | None:
    row = _latest_completed_row(session, job_id)
    if row is None:
        return None
    stored = _materialize(session, row)
    if can_reuse(stored, context, prompt_version):
        return row
    return None


def _latest_completed_row(session: Session, job_id: UUID) -> MappingAssistRun | None:
    return session.scalar(
        select(MappingAssistRun)
        .where(
            MappingAssistRun.job_id == job_id,
            MappingAssistRun.status == AssistRunStatus.COMPLETED.value,
        )
        .order_by(MappingAssistRun.attempt_number.desc())
        .limit(1)
    )


def _insert_completed(
    session: Session,
    job: ImportJob,
    context: AssistContext,
    settings: Settings,
    *,
    proposals: Sequence[ValidatedProposal],
    dropped: int,
    completion: MappingCompletion | None,
    explanations: dict[tuple[str, str], str],
) -> StoredAssistRun:
    return _insert_run(
        session,
        job,
        context,
        settings,
        status=AssistRunStatus.COMPLETED.value,
        failure_code=None,
        proposals=proposals,
        dropped=dropped,
        completion=completion,
        explanations=explanations,
    )


def _insert_fallback(
    session: Session,
    job: ImportJob,
    context: AssistContext,
    settings: Settings,
    failure_code: str,
    completion: MappingCompletion | None,
) -> StoredAssistRun:
    return _insert_run(
        session,
        job,
        context,
        settings,
        status=AssistRunStatus.FALLBACK.value,
        failure_code=failure_code,
        proposals=(),
        dropped=0,
        completion=completion,
        explanations={},
    )


def _insert_run(
    session: Session,
    job: ImportJob,
    context: AssistContext,
    settings: Settings,
    *,
    status: str,
    failure_code: str | None,
    proposals: Sequence[ValidatedProposal],
    dropped: int,
    completion: MappingCompletion | None,
    explanations: dict[tuple[str, str], str],
) -> StoredAssistRun:
    for _ in range(5):
        attempt = _next_attempt(session, job.id)
        try:
            with session.begin_nested():
                run = _new_run(
                    job,
                    context,
                    settings,
                    attempt=attempt,
                    status=status,
                    failure_code=failure_code,
                    proposal_count=len(proposals),
                    dropped=dropped,
                    completion=completion,
                )
                session.add(run)
                session.flush()
                created: list[MappingAssistSuggestion] = []
                for proposal in proposals:
                    suggestion = _new_suggestion(run, context, proposal, explanations)
                    session.add(suggestion)
                    created.append(suggestion)
                session.flush()
                stored = _stored_from(run, created)
            return stored
        except IntegrityError as exc:
            if _ATTEMPT_CONSTRAINT not in _integrity_text(exc):
                raise
    raise AssistError(
        "assist_conflict",
        "Mapping assistance could not allocate an attempt.",
        409,
    )


def _new_run(
    job: ImportJob,
    context: AssistContext,
    settings: Settings,
    *,
    attempt: int,
    status: str,
    failure_code: str | None,
    proposal_count: int,
    dropped: int,
    completion: MappingCompletion | None,
) -> MappingAssistRun:
    saved = context.run_document.get("saved_profile")
    return MappingAssistRun(
        workspace_id=job.workspace_id,
        job_id=job.id,
        attempt_number=attempt,
        context_document=context.run_document,
        context_sha256=context.run_sha256,
        schema_version=str(context.run_document["schema_version"]),
        structural_fingerprint=str(context.run_document["structural_fingerprint"]),
        saved_profile_id=UUID(str(saved["id"])) if saved else None,
        saved_profile_version=int(saved["version"]) if saved else None,
        provider=PROVIDER_NAME,
        model=settings.llm_model,
        prompt_version=settings.llm_prompt_version,
        status=status,
        failure_code=failure_code,
        eligible_count=_eligible_count(context),
        suggestion_count=proposal_count,
        dropped_count=dropped,
        openai_completion_id=completion.completion_id if completion is not None else None,
        openai_response_model=completion.response_model if completion is not None else None,
        openai_system_fingerprint=completion.system_fingerprint if completion is not None else None,
        service_tier=completion.service_tier if completion is not None else None,
        finish_reason=completion.finish_reason if completion is not None else None,
        prompt_tokens=completion.prompt_tokens if completion is not None else None,
        completion_tokens=completion.completion_tokens if completion is not None else None,
        total_tokens=completion.total_tokens if completion is not None else None,
        completion_sha256=completion.completion_sha256 if completion is not None else None,
    )


def _new_suggestion(
    run: MappingAssistRun,
    context: AssistContext,
    proposal: ValidatedProposal,
    explanations: dict[tuple[str, str], str],
) -> MappingAssistSuggestion:
    binding = context.binding(proposal.sheet_name, proposal.source_field)
    if binding is None:
        raise ValueError("a validated proposal has no assist column")
    lines = [explanations.get((proposal.sheet_name, proposal.source_field), "")]
    if proposal.reason:
        lines.append(proposal.reason)
    return MappingAssistSuggestion(
        run_id=run.id,
        job_id=run.job_id,
        workspace_id=run.workspace_id,
        sheet_name=proposal.sheet_name,
        source_field=proposal.source_field,
        canonical_entity=proposal.canonical_entity,
        canonical_field=proposal.canonical_field,
        suggestion_kind=proposal.suggestion_type,
        disposition=proposal.disposition,
        relay_rank=proposal.relay_rank,
        model_confidence=proposal.model_confidence,
        review_required=True,
        type_fit=proposal.type_fit,
        explanation=[line for line in lines if line],
        alternatives=[
            {"canonical_field": item.canonical_field, "reason": item.reason}
            for item in proposal.alternatives
        ],
        conflicts_with=list(proposal.conflicts_with) or None,
        column_context_sha256=binding.sha256,
    )


def _require_registry(proposals: Sequence[ValidatedProposal]) -> None:
    registry = get_registry()
    for proposal in proposals:
        try:
            entity = registry.entity_for(proposal.canonical_entity)
            entity.field_for(proposal.canonical_field)
            for alternative in proposal.alternatives:
                entity.field_for(alternative.canonical_field)
        except KeyError as exc:
            raise ValueError("validated proposal is not in the canonical registry") from exc


def _next_attempt(session: Session, job_id: UUID) -> int:
    current = session.scalar(
        select(func.max(MappingAssistRun.attempt_number)).where(MappingAssistRun.job_id == job_id)
    )
    return int(current or 0) + 1


def _materialize(session: Session, row: MappingAssistRun) -> StoredAssistRun:
    suggestions = list(
        session.scalars(
            select(MappingAssistSuggestion).where(MappingAssistSuggestion.run_id == row.id)
        ).all()
    )
    return _stored_from(row, suggestions)


def _stored_from(row: MappingAssistRun, suggestions: Sequence[MappingAssistSuggestion]) -> StoredAssistRun:
    return StoredAssistRun(
        id=row.id,
        attempt_number=row.attempt_number,
        status=row.status,
        failure_code=row.failure_code,
        context_document=dict(row.context_document),
        context_sha256=row.context_sha256,
        schema_version=row.schema_version,
        prompt_version=row.prompt_version,
        eligible_count=row.eligible_count,
        suggestion_count=row.suggestion_count,
        dropped_count=row.dropped_count,
        suggestions=tuple(_stored_suggestion(item) for item in suggestions),
        provider=row.provider,
        model=row.model,
    )


def _stored_suggestion(row: MappingAssistSuggestion) -> StoredSuggestion:
    conflicts = row.conflicts_with
    return StoredSuggestion(
        sheet_name=row.sheet_name,
        source_field=row.source_field,
        canonical_entity=row.canonical_entity,
        canonical_field=row.canonical_field,
        suggestion_kind=row.suggestion_kind,
        disposition=row.disposition,
        relay_rank=row.relay_rank,
        model_confidence=row.model_confidence,
        review_required=row.review_required,
        type_fit=row.type_fit,
        explanation=tuple(str(item) for item in list(row.explanation or [])),
        alternatives=tuple(dict(item) for item in list(row.alternatives or [])),
        conflicts_with=tuple(str(item) for item in conflicts) if conflicts else None,
        column_context_sha256=row.column_context_sha256,
    )


def _view_stored(
    session: Session,
    job: ImportJob,
    run: StoredAssistRun,
    context: AssistContext,
    *,
    reused: bool,
) -> AssistResult:
    return _assist_result(
        job,
        run,
        context,
        reused=reused,
        suggestions=_current_suggestions(session, job, run, context),
        latest_attempt=None,
    )


def _assist_result(
    job: ImportJob,
    run: StoredAssistRun,
    context: AssistContext,
    *,
    reused: bool,
    suggestions: tuple[AssistSuggestion, ...],
    latest_attempt: LatestAttempt | None,
) -> AssistResult:
    saved = run.context_document.get("saved_profile")
    return AssistResult(
        run_id=run.id,
        job_id=job.id,
        workspace_id=job.workspace_id,
        attempt_number=run.attempt_number,
        status=run.status,
        failure_code=run.failure_code,
        context_sha256=run.context_sha256,
        schema_version=run.schema_version,
        prompt_version=run.prompt_version,
        eligible_count=run.eligible_count,
        suggestion_count=run.suggestion_count,
        dropped_count=run.dropped_count,
        reused=reused,
        suggestions=suggestions,
        latest_attempt=latest_attempt,
        current=_run_is_current(run, context),
        structural_fingerprint=str(run.context_document["structural_fingerprint"]),
        saved_profile_id=UUID(str(saved["id"])) if saved else None,
        saved_profile_version=int(saved["version"]) if saved else None,
        provider=run.provider,
        model=run.model,
    )


def _run_is_current(run: StoredAssistRun, context: AssistContext) -> bool:
    """A run is current when its stored document still matches this scope.

    A full-job run matches the recomputed job document. A sheet-scoped run
    matches the same sheets recomputed from the current job, so a column
    added on a sheet it did not assist does not make that run stale.
    """

    if run.context_sha256 == context.run_sha256:
        return True
    stored_columns = list(run.context_document.get("columns") or [])
    sheets = {column.get("sheet_name") for column in stored_columns}
    if not sheets or any(not isinstance(name, str) for name in sheets):
        return False
    selected = [
        binding
        for binding in context.columns
        if binding.document["sheet_name"] in sheets
    ]
    stored_keys = {
        (column.get("sheet_name"), column.get("source_field")) for column in stored_columns
    }
    selected_keys = {
        (binding.document["sheet_name"], binding.document["source_field"]) for binding in selected
    }
    if stored_keys != selected_keys:
        return False
    saved = context.run_document.get("saved_profile")
    document = build_run_context(
        schema_version=str(context.run_document["schema_version"]),
        structural_fingerprint=str(context.run_document["structural_fingerprint"]),
        saved_profile_id=None if saved is None else str(saved["id"]),
        saved_profile_version=None if saved is None else int(saved["version"]),
        columns=[binding.document for binding in selected],
    )
    return run_context_sha256(document) == run.context_sha256


def _current_suggestions(
    session: Session,
    job: ImportJob,
    run: StoredAssistRun,
    context: AssistContext,
) -> tuple[AssistSuggestion, ...]:
    handoff = handoff_for(session, job, run)
    views: list[AssistSuggestion] = []
    for suggestion in sorted(run.suggestions, key=lambda item: (item.sheet_name, item.source_field)):
        views.append(
            AssistSuggestion(
                sheet_name=suggestion.sheet_name,
                source_field=suggestion.source_field,
                canonical_entity=suggestion.canonical_entity,
                canonical_field=suggestion.canonical_field,
                suggestion_kind=suggestion.suggestion_kind,
                disposition=suggestion.disposition,
                relay_rank=suggestion.relay_rank,
                model_confidence=suggestion.model_confidence,
                review_required=suggestion.review_required,
                type_fit=suggestion.type_fit,
                explanation=suggestion.explanation,
                alternatives=suggestion.alternatives,
                conflicts_with=suggestion.conflicts_with,
                column_context_sha256=suggestion.column_context_sha256,
                current=_suggestion_current(run, suggestion, context, handoff),
            )
        )
    return tuple(views)


def _suggestion_current(
    run: StoredAssistRun,
    suggestion: StoredSuggestion,
    context: AssistContext,
    handoff: ProfileHandoff,
) -> bool:
    binding = context.binding(suggestion.sheet_name, suggestion.source_field)
    if binding is None:
        return False
    try:
        original = column_context_from_run(
            run.context_document,
            suggestion.sheet_name,
            suggestion.source_field,
        )
    except KeyError:
        return False
    return column_context_matches(
        original,
        binding.document,
        stored_sha256=suggestion.column_context_sha256,
        primary=PrimarySuggestion(suggestion.disposition, suggestion.canonical_field),
        handoff=handoff,
    )


def _run_establishes(
    run: StoredAssistRun,
    completed: Sequence[StoredAssistRun],
    context: AssistContext,
    handoff_for_run: Callable[[StoredAssistRun], ProfileHandoff],
    sheet_name: str,
    source_field: str,
    disposition: str,
    canonical_field: str,
) -> bool:
    if _column_superseded(run, completed, sheet_name, source_field):
        return False
    suggestion = _primary(run, sheet_name, source_field)
    if suggestion is None or suggestion.disposition != "map":
        return False
    if suggestion.canonical_field != canonical_field or disposition != "map":
        return False
    return _suggestion_current(run, suggestion, context, handoff_for_run(run))


def _column_superseded(
    run: StoredAssistRun,
    completed: Sequence[StoredAssistRun],
    sheet_name: str,
    source_field: str,
) -> bool:
    for later in completed:
        if later.attempt_number <= run.attempt_number or later.status != AssistRunStatus.COMPLETED.value:
            continue
        if _column_eligible(later.context_document, sheet_name, source_field):
            return True
    return False


def _column_eligible(document: dict, sheet_name: str, source_field: str) -> bool:
    for column in document.get("columns", ()):
        if column.get("sheet_name") == sheet_name and column.get("source_field") == source_field:
            return column.get("eligible") is True
    return False


def _primary(run: StoredAssistRun, sheet_name: str, source_field: str) -> StoredSuggestion | None:
    for suggestion in run.suggestions:
        if suggestion.sheet_name == sheet_name and suggestion.source_field == source_field:
            return suggestion
    return None


def _decision_map(profile: MappingProfile, scope: str) -> dict[tuple[str, str], MappingDecision]:
    return {
        (mapping.sheet_name, mapping.source_field): MappingDecision(
            scope,
            _text(mapping.disposition),
            mapping.canonical_field,
        )
        for mapping in profile.field_mappings
    }


def _eligible_count(context: AssistContext) -> int:
    return sum(1 for column in context.columns if column.eligibility.eligible)


def _integrity_text(exc: IntegrityError) -> str:
    text = str(exc.orig).lower() if exc.orig is not None else str(exc).lower()
    return text


def _log_fallback(job_id: UUID, code: str, eligible: int, dropped: int) -> None:
    logger.warning(
        "mapping assist fallback job=%s code=%s eligible=%s dropped=%s",
        job_id,
        code,
        eligible,
        dropped,
    )
