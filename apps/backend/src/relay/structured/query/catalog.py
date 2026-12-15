"""Workspace catalog models, safe join discovery, and compact LLM rendering.

This module stays free of SQLAlchemy and database imports so unit tests can
exercise discovery and validation rules deterministically in memory.
"""

from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from relay.structured.semantics import DATE_KINDS, ROLE_BY_NAME

DatasetAvailability = Literal["queryable", "failed", "processing", "empty"]
JoinCardinality = Literal["one_to_one", "one_to_many", "many_to_one", "many_to_many"]

MONETARY_ROLES = frozenset({"amount", "budget_amount"})
TEMPORAL_ROLES = frozenset(DATE_KINDS)
NUMERIC_TYPES = frozenset({"integer", "decimal"})
TEMPORAL_TYPES = frozenset({"date", "datetime"})


@dataclass(frozen=True)
class DatasetStatusEntry:
    dataset_id: UUID
    dataset_name: str
    availability: DatasetAvailability
    version_id: UUID | None
    version_number: int | None
    previous_version_id: UUID | None
    filename: str | None
    status: str
    error_detail: str | None
    error_count: int
    warning_count: int
    reason: str


@dataclass(frozen=True)
class CatalogColumn:
    id: UUID
    table_id: UUID
    ordinal: int
    source_name: str
    inferred_type: str
    semantic_role: str | None
    semantic_label: str | None
    semantic_confidence: float | None
    semantic_origin: str
    validation_status: str
    null_count: int
    distinct_count: int
    duplicate_count: int
    sample_values: tuple[str, ...] = ()
    min_value: str | None = None
    max_value: str | None = None
    has_ambiguous_dates: bool = False
    has_inconsistent_currency: bool = False
    has_formulas: bool = False

    @property
    def is_monetary(self) -> bool:
        return self.semantic_role in MONETARY_ROLES

    @property
    def is_currency(self) -> bool:
        return self.semantic_role == "currency"

    @property
    def is_numeric(self) -> bool:
        return self.inferred_type in NUMERIC_TYPES or self.is_monetary

    @property
    def is_temporal(self) -> bool:
        return self.inferred_type in TEMPORAL_TYPES or self.semantic_role in TEMPORAL_ROLES

    @property
    def is_boolean(self) -> bool:
        return self.inferred_type == "boolean"

    @property
    def is_unique_key(self) -> bool:
        return self.distinct_count > 0 and self.duplicate_count == 0


@dataclass(frozen=True)
class CatalogTable:
    id: UUID
    dataset_id: UUID
    dataset_name: str
    version_id: UUID
    version_number: int
    filename: str
    name: str
    position: int
    row_count: int
    column_count: int
    blank_row_count: int
    suggested_domain: str | None
    domain_confidence: float | None
    columns: tuple[CatalogColumn, ...]
    has_formulas: bool = False
    warning_codes: tuple[str, ...] = ()
    dataset_currency_code: str | None = None
    dataset_currency_provenance: str | None = None

    def column_by_id(self, column_id: UUID) -> CatalogColumn | None:
        for column in self.columns:
            if column.id == column_id:
                return column
        return None

    def currency_columns(self) -> tuple[CatalogColumn, ...]:
        return tuple(column for column in self.columns if column.is_currency)

    def monetary_columns(self) -> tuple[CatalogColumn, ...]:
        return tuple(column for column in self.columns if column.is_monetary)


@dataclass(frozen=True)
class CatalogRelationship:
    id: str
    left_dataset_id: UUID
    left_table_id: UUID
    left_table_name: str
    left_column_id: UUID
    left_column_name: str
    right_dataset_id: UUID
    right_table_id: UUID
    right_table_name: str
    right_column_id: UUID
    right_column_name: str
    semantic_role: str
    cardinality: JoinCardinality
    right_is_unique: bool
    safe_for_aggregation: bool
    explanation: str = ""
    referential_coverage: float | None = None


@dataclass(frozen=True)
class WorkspaceCatalog:
    tables: tuple[CatalogTable, ...] = ()
    relationships: tuple[CatalogRelationship, ...] = ()
    dataset_statuses: tuple[DatasetStatusEntry, ...] = ()
    workspace_headcount: dict[str, Any] | None = None
    _tables_by_id: dict[UUID, CatalogTable] = field(init=False, repr=False, compare=False)
    _relationships_by_edge: dict[tuple[UUID, UUID, UUID, UUID], CatalogRelationship] = field(
        init=False,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "_tables_by_id", {table.id: table for table in self.tables})
        object.__setattr__(
            self,
            "_relationships_by_edge",
            {
                (rel.left_table_id, rel.left_column_id, rel.right_table_id, rel.right_column_id): rel
                for rel in self.relationships
            },
        )

    def table_by_id(self, table_id: UUID) -> CatalogTable | None:
        return self._tables_by_id.get(table_id)

    def column_by_id(self, table_id: UUID, column_id: UUID) -> CatalogColumn | None:
        table = self.table_by_id(table_id)
        if table is None:
            return None
        return table.column_by_id(column_id)

    def find_relationship(
        self,
        left_table_id: UUID,
        left_column_id: UUID,
        right_table_id: UUID,
        right_column_id: UUID,
    ) -> CatalogRelationship | None:
        return self._relationships_by_edge.get((left_table_id, left_column_id, right_table_id, right_column_id))

    def status_counts(self) -> dict[str, int]:
        counts = {"queryable": 0, "failed": 0, "processing": 0, "empty": 0}
        for entry in self.dataset_statuses:
            counts[entry.availability] = counts.get(entry.availability, 0) + 1
        return counts

    def dataset_status_by_id(self, dataset_id: UUID) -> DatasetStatusEntry | None:
        for entry in self.dataset_statuses:
            if entry.dataset_id == dataset_id:
                return entry
        return None

    def unavailable_datasets(self) -> tuple[DatasetStatusEntry, ...]:
        return tuple(entry for entry in self.dataset_statuses if entry.availability != "queryable")

    def availability_overview(self) -> str:
        if not self.dataset_statuses:
            return (
                "No structured datasets have been uploaded to this workspace yet. "
                "Upload a CSV or Excel file in Data Explorer to ask structured business questions."
            )
        if self.tables:
            counts = self.status_counts()
            return (
                f"{counts['queryable']} dataset(s) are queryable across {len(self.tables)} sheet(s)."
            )
        parts: list[str] = ["No queryable structured datasets are currently available in this workspace."]
        for entry in self.dataset_statuses:
            parts.append(entry.reason)
        return " ".join(parts)

    def render_for_llm(self) -> dict[str, Any]:
        """Compact schema-and-metadata catalog for LLM planning. Never includes full records."""

        datasets_by_id: dict[UUID, dict[str, Any]] = {}
        for table in self.tables:
            entry = datasets_by_id.setdefault(
                table.dataset_id,
                {
                    "dataset_id": str(table.dataset_id),
                    "dataset_name": table.dataset_name,
                    "version_id": str(table.version_id),
                    "version_number": table.version_number,
                    "filename": table.filename,
                    "tables": [],
                },
            )
            entry["tables"].append(
                {
                    "table_id": str(table.id),
                    "table_name": table.name,
                    "row_count": table.row_count,
                    "suggested_domain": table.suggested_domain,
                    "domain_confidence": table.domain_confidence,
                    "has_formulas": table.has_formulas,
                    "warnings": list(table.warning_codes),
                    "columns": [
                        {
                            "column_id": str(column.id),
                            "source_name": column.source_name,
                            "inferred_type": column.inferred_type,
                            "semantic_role": column.semantic_role,
                            "semantic_confidence": column.semantic_confidence,
                            "validation_status": column.validation_status,
                            "null_count": column.null_count,
                            "distinct_count": column.distinct_count,
                            "duplicate_count": column.duplicate_count,
                            "min_value": column.min_value,
                            "max_value": column.max_value,
                            "sample_values": list(column.sample_values[:5]),
                            "has_ambiguous_dates": column.has_ambiguous_dates,
                            "has_inconsistent_currency": column.has_inconsistent_currency,
                            "has_formulas": column.has_formulas,
                        }
                        for column in table.columns
                    ],
                }
            )
        payload = {
            "queryable_datasets": list(datasets_by_id.values()),
            "unavailable_datasets": [
                {
                    "dataset_id": str(item.dataset_id),
                    "dataset_name": item.dataset_name,
                    "availability": item.availability,
                    "version_number": item.version_number,
                    "status": item.status,
                    "reason": item.reason,
                }
                for item in self.unavailable_datasets()
            ],
            "verified_relationships": [
                {
                    "relationship_id": rel.id,
                    "left_table_id": str(rel.left_table_id),
                    "left_table_name": rel.left_table_name,
                    "left_column_id": str(rel.left_column_id),
                    "left_column_name": rel.left_column_name,
                    "right_dataset_id": str(rel.right_dataset_id),
                    "right_table_id": str(rel.right_table_id),
                    "right_table_name": rel.right_table_name,
                    "right_column_id": str(rel.right_column_id),
                    "right_column_name": rel.right_column_name,
                    "semantic_role": rel.semantic_role,
                    "cardinality": rel.cardinality,
                    "safe_for_aggregation": rel.safe_for_aggregation,
                }
                for rel in self.relationships
            ],
        }
        if self.workspace_headcount is not None:
            payload["workspace_headcount"] = self.workspace_headcount
        return payload


def discover_safe_relationships(tables: tuple[CatalogTable, ...]) -> tuple[CatalogRelationship, ...]:
    """Discover directed safe joins where the joined (right) dimension key is unique.

    Only shared identifier semantic roles (``role.identifies == True``) are
    considered. A join ``left -> right`` is emitted only when the right side has
    at least one populated key, zero duplicate keys, and no null keys on the
    identifying dimension (preventing fan-out). When both tables share an
    identifier role and both are unique, the join is ``one_to_one``; when only
    the right table is unique, the join is ``many_to_one``.
    """

    found: list[CatalogRelationship] = []
    seen: set[tuple[UUID, UUID, UUID, UUID]] = set()
    by_role: dict[str, list[tuple[CatalogTable, CatalogColumn]]] = {}
    for table in tables:
        for column in table.columns:
            if column.semantic_role is None:
                continue
            role = ROLE_BY_NAME.get(column.semantic_role)
            if role is None or not role.identifies:
                continue
            by_role.setdefault(role.name, []).append((table, column))

    for role_name, entries in sorted(by_role.items()):
        role = ROLE_BY_NAME[role_name]
        for left_table, left_col in entries:
            for right_table, right_col in entries:
                if left_table.id == right_table.id:
                    continue
                if not right_col.is_unique_key:
                    continue
                # Require the joined dimension key to be free of nulls when
                # representing a canonical entity key (avoids silent key drops).
                if right_col.null_count > 0:
                    continue
                # Avoid inventing arbitrary peer-to-peer joins between two
                # unrelated fact tables that happen to both contain a single
                # unique value: require either the right table's domain matches
                # the identifier's owning domain, or the left column has
                # repeating foreign-key references (many_to_one).
                right_owns_entity = right_table.suggested_domain in role.domains
                left_owns_entity = left_table.suggested_domain in role.domains
                left_is_many = left_col.duplicate_count > 0
                # Do not invent a join between two tables that both represent the
                # same entity domain (e.g. two separate Vendors uploads).
                if right_owns_entity and left_owns_entity:
                    continue
                if not right_owns_entity and not left_is_many:
                    continue
                cardinality: JoinCardinality = "many_to_one" if left_is_many else "one_to_one"
                edge = (left_table.id, left_col.id, right_table.id, right_col.id)
                if edge in seen:
                    continue
                seen.add(edge)
                found.append(
                    CatalogRelationship(
                        id=f"{left_table.id}:{left_col.id}->{right_table.id}:{right_col.id}",
                        left_dataset_id=left_table.dataset_id,
                        left_table_id=left_table.id,
                        left_table_name=left_table.name,
                        left_column_id=left_col.id,
                        left_column_name=left_col.source_name,
                        right_dataset_id=right_table.dataset_id,
                        right_table_id=right_table.id,
                        right_table_name=right_table.name,
                        right_column_id=right_col.id,
                        right_column_name=right_col.source_name,
                        semantic_role=role_name,
                        cardinality=cardinality,
                        right_is_unique=True,
                        safe_for_aggregation=True,
                    )
                )
    return tuple(found)


def dataset_status_reason(
    *,
    dataset_name: str,
    availability: DatasetAvailability,
    version_number: int | None,
    previous_version_id: UUID | None,
    status: str,
    error_detail: str | None,
    error_count: int,
) -> str:
    version_label = f"version {version_number}" if version_number is not None else "latest upload"
    if availability == "queryable":
        return f"Dataset '{dataset_name}' ({version_label}) is ready and queryable."
    if availability == "processing":
        return f"Dataset '{dataset_name}' ({version_label}) is still {status} and is not queryable yet."
    if availability == "empty":
        return f"Dataset '{dataset_name}' ({version_label}) has no non-empty data rows."
    # availability == "failed"
    detail = f" ({error_detail})" if error_detail else (
        f" ({error_count} blocking error(s))" if error_count else ""
    )
    if previous_version_id is not None or (version_number is not None and version_number > 1):
        return (
            f"Dataset '{dataset_name}' {version_label} failed validation{detail} and is excluded. "
            "Relay does not silently fall back to an earlier version."
        )
    return f"Dataset '{dataset_name}' ({version_label}) failed validation{detail} and is excluded."
