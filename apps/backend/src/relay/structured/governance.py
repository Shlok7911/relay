"""Workspace data governance: headcount source, currency metadata, corrections.

Business rules live here so routes and the assistant share one validation
path. Workspace identity always comes from the server context; a dataset id
supplied by a client is only ever a candidate that is revalidated against
the workspace before use.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from relay.models.enums import StructuredDatasetStatus
from relay.fx.codes import ISO_4217, normalize_currency
from relay.fx.policy import KNOWN_PROVIDERS
from relay.models.fx import WorkspaceFxPolicy, WorkspaceReportingCurrency
from relay.models.structured import (
    DatasetCurrencyMetadata,
    StructuredColumn,
    StructuredDataset,
    StructuredDatasetVersion,
    StructuredTable,
    WorkspaceHeadcountConfig,
)
from relay.structured.errors import StructuredError
from relay.structured.semantics import normalize_header
from relay.structured.validate import CURRENCY_CODES

_EMPLOYEE_ID_NAMES = frozenset(
    {"employee_id", "emp_id", "employee_number", "staff_id", "employee_ref"}
)


@dataclass(frozen=True)
class ReportingCurrencyResolution:
    status: str  # configured | unconfigured
    currency_code: str | None = None


@dataclass(frozen=True)
class HeadcountResolution:
    status: str  # configured | unconfigured | unavailable
    dataset_id: UUID | None = None
    dataset_name: str | None = None
    reason: str | None = None


def employee_compatible_tables(session: Session, workspace_id: UUID, version_id: UUID) -> list[StructuredTable]:
    """Tables in one version that can serve as an employee roster.

    Mirrors the query layer's roster rule: a project table is never a
    roster, and a roster needs a department/name signal plus a usable
    record identity (an identifying employee column or a populated
    employee reference column). Rows themselves are never inspected here
    beyond stored column profile counts.
    """

    tables = list(
        session.scalars(
            select(StructuredTable).where(
                StructuredTable.version_id == version_id,
                StructuredTable.workspace_id == workspace_id,
            )
        ).all()
    )
    found: list[StructuredTable] = []
    for table in tables:
        if table.is_empty or table.row_count == 0:
            continue
        blob = f"{table.name}".lower()
        if table.suggested_domain == "projects" or "project" in blob:
            continue
        columns = list(
            session.scalars(
                select(StructuredColumn).where(
                    StructuredColumn.table_id == table.id,
                    StructuredColumn.workspace_id == workspace_id,
                )
            ).all()
        )
        names = {normalize_header(column.source_name) for column in columns}
        if table.suggested_domain == "employees":
            roster = bool(names & {"department", "employee_name", "first_name", "staff_name"})
        else:
            roster = "employee_ref" in names and "department" in names
        if not roster:
            continue
        identity = any(
            (column.semantic_role == "employee_id" or normalize_header(column.source_name) in _EMPLOYEE_ID_NAMES)
            and column.distinct_count > 0
            and column.null_count < table.row_count
            for column in columns
        )
        if identity:
            found.append(table)
    return found


def get_headcount_config(session: Session, workspace_id: UUID) -> WorkspaceHeadcountConfig | None:
    return session.get(WorkspaceHeadcountConfig, workspace_id)


def set_headcount_source(
    session: Session, workspace_id: UUID, dataset_id: UUID | None
) -> HeadcountResolution:
    if dataset_id is None:
        config = get_headcount_config(session, workspace_id)
        if config is not None:
            session.delete(config)
            session.flush()
        return HeadcountResolution(status="unconfigured")
    dataset = session.scalar(
        select(StructuredDataset).where(
            StructuredDataset.id == dataset_id,
            StructuredDataset.workspace_id == workspace_id,
        )
    )
    if dataset is None:
        raise StructuredError(
            "dataset_not_found",
            "That dataset does not exist in this workspace.",
            status_code=404,
        )
    version = session.scalar(
        select(StructuredDatasetVersion).where(
            StructuredDatasetVersion.dataset_id == dataset.id,
            StructuredDatasetVersion.workspace_id == workspace_id,
            StructuredDatasetVersion.is_current.is_(True),
        )
    )
    if version is None or version.status != StructuredDatasetStatus.READY.value:
        raise StructuredError(
            "headcount_dataset_unavailable",
            "The selected dataset has no ready current version.",
            status_code=400,
        )
    if not employee_compatible_tables(session, workspace_id, version.id):
        raise StructuredError(
            "headcount_dataset_incompatible",
            "The selected dataset is not an employee roster with a usable employee identifier.",
            status_code=400,
        )
    config = get_headcount_config(session, workspace_id)
    if config is None:
        config = WorkspaceHeadcountConfig(workspace_id=workspace_id)
        session.add(config)
    config.headcount_dataset_id = dataset.id
    config.dataset_name_snapshot = dataset.name
    session.flush()
    return HeadcountResolution(status="configured", dataset_id=dataset.id, dataset_name=dataset.name)


def resolve_headcount_source(session: Session, workspace_id: UUID) -> HeadcountResolution:
    """Server-side resolution used during assistant query execution."""

    config = get_headcount_config(session, workspace_id)
    if config is None:
        return HeadcountResolution(status="unconfigured")
    name = config.dataset_name_snapshot
    if config.headcount_dataset_id is None:
        return HeadcountResolution(
            status="unavailable",
            dataset_name=name,
            reason=(
                f"The configured authoritative headcount source ({name or 'a deleted dataset'}) "
                "is no longer available. Choose a new headcount source in Data Explorer settings; "
                "no other employee dataset was substituted."
            ),
        )
    dataset = session.scalar(
        select(StructuredDataset).where(
            StructuredDataset.id == config.headcount_dataset_id,
            StructuredDataset.workspace_id == workspace_id,
        )
    )
    if dataset is None:
        return HeadcountResolution(
            status="unavailable",
            dataset_name=name,
            reason=(
                "The configured authoritative headcount source is no longer available. "
                "Choose a new headcount source in Data Explorer settings; "
                "no other employee dataset was substituted."
            ),
        )
    version = session.scalar(
        select(StructuredDatasetVersion).where(
            StructuredDatasetVersion.dataset_id == dataset.id,
            StructuredDatasetVersion.workspace_id == workspace_id,
            StructuredDatasetVersion.is_current.is_(True),
        )
    )
    if version is None or version.status != StructuredDatasetStatus.READY.value:
        return HeadcountResolution(
            status="unavailable",
            dataset_id=dataset.id,
            dataset_name=dataset.name,
            reason=(
                f"The configured authoritative headcount source ({dataset.name}) has no ready "
                "current version. No other employee dataset was substituted."
            ),
        )
    if not employee_compatible_tables(session, workspace_id, version.id):
        return HeadcountResolution(
            status="unavailable",
            dataset_id=dataset.id,
            dataset_name=dataset.name,
            reason=(
                f"The configured authoritative headcount source ({dataset.name}) is no longer an "
                "employee-compatible dataset. No other employee dataset was substituted."
            ),
        )
    return HeadcountResolution(status="configured", dataset_id=dataset.id, dataset_name=dataset.name)


def get_currency_metadata(
    session: Session, workspace_id: UUID, version_id: UUID
) -> DatasetCurrencyMetadata | None:
    return session.scalar(
        select(DatasetCurrencyMetadata).where(
            DatasetCurrencyMetadata.version_id == version_id,
            DatasetCurrencyMetadata.workspace_id == workspace_id,
        )
    )


def set_currency_metadata(
    session: Session,
    workspace_id: UUID,
    dataset_id: UUID,
    version: StructuredDatasetVersion,
    *,
    currency_code: str,
    source_reference: str,
    supplied_by: str = "workspace_admin",
) -> DatasetCurrencyMetadata:
    code = currency_code.strip().upper()
    if code not in CURRENCY_CODES:
        raise StructuredError(
            "unknown_currency", "That currency code is not a recognised ISO 4217 code.", status_code=400
        )
    reference = source_reference.strip()
    if not reference:
        raise StructuredError(
            "currency_provenance_required",
            "State where this currency was explicitly recorded.",
            status_code=400,
        )
    existing = get_currency_metadata(session, workspace_id, version.id)
    if existing is None:
        existing = DatasetCurrencyMetadata(
            workspace_id=workspace_id,
            dataset_id=dataset_id,
            version_id=version.id,
            currency_code=code,
            provenance_type="manual_admin",
            source_reference=reference,
            supplied_by=supplied_by.strip() or "workspace_admin",
        )
        session.add(existing)
    else:
        existing.currency_code = code
        existing.provenance_type = "manual_admin"
        existing.source_reference = reference
        existing.supplied_by = supplied_by.strip() or "workspace_admin"
    session.flush()
    return existing


def currency_status_for_version(
    session: Session, workspace_id: UUID, dataset_id: UUID, version: StructuredDatasetVersion
) -> dict:
    """Display status: a source column wins over manually supplied metadata."""

    tables = list(
        session.scalars(
            select(StructuredTable).where(
                StructuredTable.version_id == version.id,
                StructuredTable.workspace_id == workspace_id,
            )
        ).all()
    )
    has_source_column = False
    for table in tables:
        roles = session.scalars(
            select(StructuredColumn.semantic_role).where(
                StructuredColumn.table_id == table.id,
                StructuredColumn.workspace_id == workspace_id,
            )
        ).all()
        if "currency" in roles:
            has_source_column = True
            break
    metadata = get_currency_metadata(session, workspace_id, version.id)
    if has_source_column:
        return {
            "status": "known",
            "currency_code": None,
            "provenance_type": "source_column",
            "source_reference": "Recorded in a currency column of the source dataset.",
            "supplied_by": None,
            "dataset_id": dataset_id,
            "version_id": version.id,
            "updated_at": None,
        }
    if metadata is not None:
        return {
            "status": "known",
            "currency_code": metadata.currency_code,
            "provenance_type": metadata.provenance_type,
            "source_reference": metadata.source_reference,
            "supplied_by": metadata.supplied_by,
            "dataset_id": dataset_id,
            "version_id": version.id,
            "updated_at": metadata.updated_at,
        }
    return {
        "status": "not_recorded",
        "currency_code": None,
        "provenance_type": None,
        "source_reference": None,
        "supplied_by": None,
        "dataset_id": dataset_id,
        "version_id": version.id,
        "updated_at": None,
    }


PROJECT_START_CORRECTION_REASON = (
    "R3.9 data correction: project_register.start_date was stored with the "
    "employee hire_date semantic role. A project start date is not a hire date."
)


def correct_project_start_date(
    session: Session,
    workspace_id: UUID,
    *,
    dataset_name: str = "project_register",
) -> dict:
    """Idempotently correct one stored project start_date role in a workspace.

    Scoped to the exact workspace, dataset, current version and column.
    Source cell values are never touched. Running it again after the role
    already reads project_start_date (with an audit row) is a no-op.
    """

    from relay.models.structured import StructuredColumnCorrection
    from relay.structured.pipeline import correct_column, list_columns, list_tables, resolve_version

    dataset = session.scalar(
        select(StructuredDataset).where(
            StructuredDataset.workspace_id == workspace_id,
            StructuredDataset.name == dataset_name,
        )
    )
    if dataset is None:
        return {"status": "dataset_not_found", "dataset_name": dataset_name}
    version = resolve_version(session, workspace_id, dataset.id, None)
    for table in list_tables(session, workspace_id, version):
        for column in list_columns(session, workspace_id, table):
            if normalize_header(column.source_name) != "start_date":
                continue
            if column.semantic_role == "project_start_date":
                audited = session.scalar(
                    select(StructuredColumnCorrection).where(
                        StructuredColumnCorrection.column_id == column.id,
                        StructuredColumnCorrection.workspace_id == workspace_id,
                        StructuredColumnCorrection.corrected_role == "project_start_date",
                    )
                )
                return {
                    "status": "already_correct",
                    "dataset_id": str(dataset.id),
                    "version_id": str(version.id),
                    "version_number": version.version_number,
                    "column_id": str(column.id),
                    "source_name": column.source_name,
                    "semantic_role": column.semantic_role,
                    "audited": audited is not None,
                }
            if column.semantic_role != "hire_date":
                return {
                    "status": "unexpected_role",
                    "dataset_id": str(dataset.id),
                    "version_id": str(version.id),
                    "column_id": str(column.id),
                    "source_name": column.source_name,
                    "semantic_role": column.semantic_role,
                }
            correct_column(
                session,
                workspace_id,
                dataset.id,
                column.id,
                "project_start_date",
                reason=PROJECT_START_CORRECTION_REASON,
                provenance="r39_data_correction",
            )
            return {
                "status": "corrected",
                "dataset_id": str(dataset.id),
                "version_id": str(version.id),
                "version_number": version.version_number,
                "column_id": str(column.id),
                "source_name": column.source_name,
                "original_role": "hire_date",
                "corrected_role": "project_start_date",
            }
    return {"status": "column_not_found", "dataset_name": dataset_name}


def get_reporting_currency(session: Session, workspace_id: UUID) -> ReportingCurrencyResolution:
    row = session.get(WorkspaceReportingCurrency, workspace_id)
    if row is None:
        return ReportingCurrencyResolution(status="unconfigured")
    return ReportingCurrencyResolution(status="configured", currency_code=row.currency_code)


def set_reporting_currency(
    session: Session, workspace_id: UUID, currency_code: str | None
) -> ReportingCurrencyResolution:
    if currency_code is None or not str(currency_code).strip():
        existing = session.get(WorkspaceReportingCurrency, workspace_id)
        if existing is not None:
            session.delete(existing)
            session.flush()
        return ReportingCurrencyResolution(status="unconfigured")
    code = normalize_currency(currency_code)
    if code not in ISO_4217:
        raise StructuredError(
            "unknown_currency",
            "That currency code is not a recognised ISO 4217 code.",
            status_code=400,
        )
    existing = session.get(WorkspaceReportingCurrency, workspace_id)
    if existing is None:
        existing = WorkspaceReportingCurrency(workspace_id=workspace_id, currency_code=code)
        session.add(existing)
    else:
        existing.currency_code = code
    session.flush()
    return ReportingCurrencyResolution(status="configured", currency_code=code)


@dataclass(frozen=True)
class FxPolicyResolution:
    preferred_provider: str
    allow_fallback: bool
    origin: str
    default_purpose: str = "management_reporting"
    allowed_rate_types: frozenset[str] = frozenset({"reference", "official_buy", "official_buy_cross"})
    allow_triangulation: bool = False
    allow_indicative: bool = True
    accounting_configured: bool = False
    settlement_configured: bool = False

    def as_rate_policy(self):
        from relay.fx.policy import RatePolicy

        return RatePolicy(
            preferred_provider=self.preferred_provider,
            allow_fallback=self.allow_fallback,
            allowed_rate_types=self.allowed_rate_types,
            allow_triangulation=self.allow_triangulation,
            allow_indicative=self.allow_indicative,
            accounting_configured=self.accounting_configured,
            settlement_configured=self.settlement_configured,
            default_purpose=self.default_purpose,
        )


def _resolution_from_row(row: WorkspaceFxPolicy, origin: str) -> FxPolicyResolution:
    from relay.fx.errors import FxError
    from relay.fx.valuation import parse_allowed_rate_types

    try:
        allowed = parse_allowed_rate_types(row.allowed_rate_types)
    except FxError as exc:
        raise StructuredError(exc.code, exc.message, status_code=409) from exc
    return FxPolicyResolution(
        row.preferred_provider,
        bool(row.allow_fallback),
        origin,
        default_purpose=row.default_valuation_purpose,
        allowed_rate_types=allowed,
        allow_triangulation=bool(row.allow_triangulation),
        allow_indicative=bool(row.allow_indicative),
        accounting_configured=bool(row.accounting_configured),
        settlement_configured=bool(row.settlement_configured),
    )


def fx_policy_for_workspace(session: Session, workspace_id: UUID) -> FxPolicyResolution:
    from relay.core.config import get_settings
    from relay.fx.policy import DEFAULT_ALLOWED_RATE_TYPES, DEFAULT_VALUATION_PURPOSE

    settings = get_settings()
    preferred = settings.fx_preferred_provider.strip().lower()
    if preferred not in KNOWN_PROVIDERS:
        preferred = "frankfurter"
    row = session.get(WorkspaceFxPolicy, workspace_id)
    if row is None:
        return FxPolicyResolution(
            preferred,
            bool(settings.fx_allow_fallback),
            "system",
            default_purpose=DEFAULT_VALUATION_PURPOSE,
            allowed_rate_types=DEFAULT_ALLOWED_RATE_TYPES,
            allow_triangulation=False,
            allow_indicative=True,
            accounting_configured=False,
            settlement_configured=False,
        )
    return _resolution_from_row(row, "workspace")


def set_fx_policy(
    session: Session,
    workspace_id: UUID,
    preferred_provider: str,
    allow_fallback: bool,
    *,
    default_purpose: str | None = None,
    allowed_rate_types: list[str] | None = None,
    allow_triangulation: bool | None = None,
    allow_indicative: bool | None = None,
    accounting_configured: bool | None = None,
    settlement_configured: bool | None = None,
) -> FxPolicyResolution:
    from relay.fx.errors import FxError
    from relay.fx.policy import DEFAULT_ALLOWED_RATE_TYPES, DEFAULT_VALUATION_PURPOSE
    from relay.fx.valuation import RATE_ACCOUNTING, RATE_SETTLEMENT, parse_allowed_rate_types, validate_policy_update

    provider = preferred_provider.strip().lower()
    if provider not in KNOWN_PROVIDERS:
        raise StructuredError(
            "unknown_fx_provider",
            "The provider must be frankfurter or qcb.",
            status_code=400,
        )
    existing = session.get(WorkspaceFxPolicy, workspace_id)
    purpose = default_purpose if default_purpose is not None else (
        existing.default_valuation_purpose if existing is not None else DEFAULT_VALUATION_PURPOSE
    )
    indicative = allow_indicative if allow_indicative is not None else (
        bool(existing.allow_indicative) if existing is not None else True
    )
    accounting = accounting_configured if accounting_configured is not None else (
        bool(existing.accounting_configured) if existing is not None else False
    )
    settlement = settlement_configured if settlement_configured is not None else (
        bool(existing.settlement_configured) if existing is not None else False
    )
    triangulation = allow_triangulation if allow_triangulation is not None else (
        bool(existing.allow_triangulation) if existing is not None else False
    )
    if allowed_rate_types is not None:
        try:
            allowed = set(parse_allowed_rate_types(allowed_rate_types))
        except FxError as exc:
            raise StructuredError(exc.code, exc.message, status_code=400) from exc
    elif existing is not None:
        try:
            allowed = set(parse_allowed_rate_types(existing.allowed_rate_types))
        except FxError as exc:
            raise StructuredError(exc.code, exc.message, status_code=409) from exc
    else:
        allowed = set(DEFAULT_ALLOWED_RATE_TYPES)
    if accounting:
        allowed.add(RATE_ACCOUNTING)
    else:
        allowed.discard(RATE_ACCOUNTING)
    if settlement:
        allowed.add(RATE_SETTLEMENT)
    else:
        allowed.discard(RATE_SETTLEMENT)
    try:
        validate_policy_update(
            allow_triangulation=triangulation,
            default_purpose=purpose,
            allowed_rate_types=frozenset(allowed),
            accounting_configured=accounting,
            settlement_configured=settlement,
        )
    except FxError as exc:
        raise StructuredError(exc.code, exc.message, status_code=400) from exc
    stored_types = ",".join(sorted(allowed))
    if existing is None:
        existing = WorkspaceFxPolicy(
            workspace_id=workspace_id,
            preferred_provider=provider,
            allow_fallback=allow_fallback,
            default_valuation_purpose=purpose,
            allowed_rate_types=stored_types,
            allow_triangulation=False,
            allow_indicative=indicative,
            accounting_configured=accounting,
            settlement_configured=settlement,
        )
        session.add(existing)
    else:
        existing.preferred_provider = provider
        existing.allow_fallback = allow_fallback
        existing.default_valuation_purpose = purpose
        existing.allowed_rate_types = stored_types
        existing.allow_triangulation = False
        existing.allow_indicative = indicative
        existing.accounting_configured = accounting
        existing.settlement_configured = settlement
    session.flush()
    return _resolution_from_row(existing, "workspace")
