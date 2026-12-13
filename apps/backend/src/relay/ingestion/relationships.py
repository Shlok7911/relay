"""Resolve confirmed references inside one dataset.

Mapping chooses a canonical field. This module matches identifier tokens
after that choice. It does not import the mapping package, does not call a
model, and does not write database rows. An identifier that matches more
than one target row stays unresolved.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from relay.registry.types import CanonicalEntity, Registry, Severity
from relay.schemas.relationships import (
    CandidateEvidence,
    ConfirmedField,
    RelationshipSpec,
    ResolutionResult,
    ResolvedIssue,
    ResolvedLink,
    SourceSheet,
)

_LEVEL = re.compile(r"^L([1-9]|10)$")
_TRUE = frozenset({"true", "yes", "1"})
_FALSE = frozenset({"false", "no", "0"})
_FORMULA_NOTE = " The cell was a formula and was not evaluated."


@dataclass(frozen=True)
class _Row:
    sheet_name: str
    source_row: int
    entity: str
    values: dict[str, str]
    sources: dict[str, str]
    formula_fields: frozenset[str]


@dataclass(frozen=True)
class _Hit:
    sheet_name: str
    source_row: int
    identifier: str


@dataclass
class _Index:
    hits: dict[tuple[str, str], list[_Hit]] = field(default_factory=dict)
    entities: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class _FieldPolicy:
    dangling: str
    cardinality: str


def resolve_relationships(
    sheets: tuple[SourceSheet, ...] | list[SourceSheet],
    mappings: tuple[ConfirmedField, ...] | list[ConfirmedField],
    registry: Registry,
    candidates: tuple[CandidateEvidence, ...] | list[CandidateEvidence] = (),
    relationship_specs: Sequence[RelationshipSpec] | None = None,
) -> ResolutionResult:
    """Match mapped references against identifier columns in ``sheets``.

    ``relationship_specs is None`` walks the registry. A sequence, including
    an empty one, resolves those foreign keys and no others.
    """

    by_name = {sheet.name: sheet for sheet in sheets}
    mapped = _mapped_fields(mappings, by_name)
    rows = _rows(sheets, mapped)
    index = _index_identifiers(rows, registry)
    issues: list[ResolvedIssue] = []
    issues.extend(_identifier_issues(index, rows, registry))
    links, policies = _links(rows, registry, index, candidates, mapped, relationship_specs)
    issues.extend(_link_issues(links, registry, policies))
    issues.extend(_cardinality_violations(links, policies))
    issues.extend(_manager_cycles(links, index, registry))
    issues.extend(_level_inversions(links, rows, registry))
    issues.extend(_leadership(rows, registry))
    order, self_refs, cycles, blocked = _dependencies(mapped, registry, relationship_specs)
    issues.extend(_dependency_issues(cycles, blocked))
    issues.sort(key=_issue_key)
    links.sort(key=_link_key)
    counts = _counts(links)
    blocking = sum(1 for issue in issues if issue.severity == Severity.ERROR.value)
    warnings = sum(1 for issue in issues if issue.severity == Severity.WARNING.value)
    return ResolutionResult(
        links=tuple(links),
        issues=tuple(issues),
        dependency_order=order,
        self_references=self_refs,
        entity_cycles=cycles,
        blocked_entities=blocked,
        blocking_count=blocking,
        warning_count=warnings,
        **counts,
    )


def _mapped_fields(
    mappings: tuple[ConfirmedField, ...] | list[ConfirmedField],
    sheets: dict[str, SourceSheet],
) -> dict[str, dict[str, ConfirmedField]]:
    grouped: dict[str, dict[str, ConfirmedField]] = {}
    for mapping in mappings:
        sheet = sheets.get(mapping.sheet_name)
        if sheet is None or mapping.disposition != "map":
            continue
        if not mapping.canonical_field or not mapping.canonical_entity:
            continue
        if sheet.classified_entity != mapping.canonical_entity:
            continue
        if mapping.source_field not in sheet.headers:
            continue
        grouped.setdefault(mapping.sheet_name, {})[mapping.canonical_field] = mapping
    return grouped


def _rows(
    sheets: tuple[SourceSheet, ...] | list[SourceSheet],
    mapped: dict[str, dict[str, ConfirmedField]],
) -> list[_Row]:
    rows: list[_Row] = []
    for sheet in sheets:
        fields = mapped.get(sheet.name)
        entity = sheet.classified_entity
        if not fields or not entity:
            continue
        ordinals = {name: index for index, name in enumerate(sheet.headers)}
        coordinates = sheet.source_rows or tuple(range(sheet.header_row + 1, sheet.header_row + 1 + len(sheet.rows)))
        for position, cells in enumerate(sheet.rows):
            source_row = coordinates[position] if position < len(coordinates) else sheet.header_row + 1 + position
            values: dict[str, str] = {}
            sources: dict[str, str] = {}
            formulas: set[str] = set()
            for canonical, mapping in fields.items():
                ordinal = ordinals[mapping.source_field]
                raw = cells[ordinal] if ordinal < len(cells) else ""
                values[canonical] = raw
                sources[canonical] = mapping.source_field
                if (source_row, ordinal) in sheet.formula_cells:
                    formulas.add(canonical)
            rows.append(
                _Row(
                    sheet_name=sheet.name,
                    source_row=source_row,
                    entity=entity,
                    values=values,
                    sources=sources,
                    formula_fields=frozenset(formulas),
                )
            )
    return rows


def _index_identifiers(rows: list[_Row], registry: Registry) -> _Index:
    index = _Index()
    for row in rows:
        entity = _entity(registry, row.entity)
        if entity is None:
            continue
        primary = entity.primary_field().name
        if primary not in row.values:
            continue
        index.entities.add(row.entity)
        token = _token(row.values[primary])
        if token is None:
            continue
        index.hits.setdefault((row.entity, token), []).append(
            _Hit(sheet_name=row.sheet_name, source_row=row.source_row, identifier=token)
        )
    return index


def _identifier_issues(index: _Index, rows: list[_Row], registry: Registry) -> list[ResolvedIssue]:
    issues: list[ResolvedIssue] = []
    for row in rows:
        entity = _entity(registry, row.entity)
        if entity is None:
            continue
        primary = entity.primary_field().name
        if primary not in row.values:
            continue
        token = _token(row.values[primary])
        source_field = row.sources.get(primary)
        if token is None:
            issues.append(
                _issue(
                    Severity.ERROR.value,
                    "missing_source_identifier",
                    f"The {row.entity} source identifier is empty.",
                    sheet_name=row.sheet_name,
                    source_row=row.source_row,
                    field_name=source_field,
                    target_entity=row.entity,
                )
            )
            continue
        hits = index.hits.get((row.entity, token), [])
        if len(hits) > 1:
            issues.append(
                _issue(
                    Severity.ERROR.value,
                    "duplicate_source_identifier",
                    f"Source identifier {token!r} appears on more than one {row.entity} row.",
                    sheet_name=row.sheet_name,
                    source_row=row.source_row,
                    field_name=source_field,
                    target_entity=row.entity,
                    target_identifier=token,
                )
            )
    return issues


def _links(
    rows: list[_Row],
    registry: Registry,
    index: _Index,
    candidates: tuple[CandidateEvidence, ...] | list[CandidateEvidence],
    mapped: dict[str, dict[str, ConfirmedField]],
    specs: Sequence[RelationshipSpec] | None,
) -> tuple[list[ResolvedLink], dict[int, _FieldPolicy]]:
    links: list[ResolvedLink] = []
    policies: dict[int, _FieldPolicy] = {}
    if specs is None:
        for row in rows:
            entity = _entity(registry, row.entity)
            if entity is None:
                continue
            for relationship in entity.relationships:
                _append_link(
                    links,
                    policies,
                    row,
                    registry,
                    index,
                    candidates,
                    mapped,
                    field_name=relationship.field,
                    target_entity=relationship.target_entity,
                    policy=_FieldPolicy(
                        dangling=relationship.dangling.value,
                        cardinality=relationship.cardinality.value,
                    ),
                )
        return links, policies
    by_entity: dict[str, list[RelationshipSpec]] = {}
    for spec in specs:
        by_entity.setdefault(spec.fk_entity, []).append(spec)
    for row in rows:
        for spec in by_entity.get(row.entity, ()):
            _append_link(
                links,
                policies,
                row,
                registry,
                index,
                candidates,
                mapped,
                field_name=spec.fk_field,
                target_entity=spec.referenced_entity,
                policy=_FieldPolicy(dangling=spec.dangling, cardinality=spec.cardinality),
            )
    return links, policies


def _append_link(
    links: list[ResolvedLink],
    policies: dict[int, _FieldPolicy],
    row: _Row,
    registry: Registry,
    index: _Index,
    candidates: tuple[CandidateEvidence, ...] | list[CandidateEvidence],
    mapped: dict[str, dict[str, ConfirmedField]],
    *,
    field_name: str,
    target_entity: str,
    policy: _FieldPolicy,
) -> None:
    if field_name not in row.values:
        return
    entity = _entity(registry, row.entity)
    primary = entity.primary_field().name if entity is not None else None
    source_identifier = _token(row.values[primary]) if primary is not None and primary in row.values else None
    raw = row.values[field_name]
    token = _token(raw)
    source_field = row.sources.get(field_name, field_name)
    evidence = _evidence(candidates, row.sheet_name, source_field, target_entity, mapped, registry)
    status, hit = _status(target_entity, token, index)
    link = ResolvedLink(
        sheet_name=row.sheet_name,
        source_row=row.source_row,
        source_field=source_field,
        source_entity=row.entity,
        source_identifier=source_identifier,
        canonical_field=field_name,
        target_entity=target_entity,
        reference_value=raw,
        normalized_value=token,
        status=status,
        target_sheet=None if hit is None else hit.sheet_name,
        target_source_row=None if hit is None else hit.source_row,
        target_source_identifier=None if hit is None else hit.identifier,
        evidence=evidence,
        formula=field_name in row.formula_fields,
    )
    policies[id(link)] = policy
    links.append(link)


def _status(target: str, token: str | None, index: _Index) -> tuple[str, _Hit | None]:
    if token is None:
        return "empty", None
    if target not in index.entities:
        return "target_absent", None
    hits = index.hits.get((target, token), [])
    if len(hits) == 1:
        return "resolved", hits[0]
    if len(hits) > 1:
        return "ambiguous", None
    return "missing", None


def _link_issues(
    links: list[ResolvedLink],
    registry: Registry,
    policies: dict[int, _FieldPolicy],
) -> list[ResolvedIssue]:
    issues: list[ResolvedIssue] = []
    for link in links:
        entity = _entity(registry, link.source_entity or "")
        policy = policies.get(id(link))
        if entity is None or policy is None:
            continue
        try:
            field = entity.field_for(link.canonical_field)
        except KeyError:
            continue
        formula = _formula_suffix(link)
        if link.status == "empty":
            if field.required:
                issues.append(
                    _issue(
                        Severity.ERROR.value,
                        "empty_reference",
                        f"{link.canonical_field} is required and the cell is empty.{formula}",
                        sheet_name=link.sheet_name,
                        source_row=link.source_row,
                        field_name=link.source_field,
                        target_entity=link.target_entity,
                    )
                )
            continue
        if link.status == "missing":
            issues.append(
                _issue(
                    policy.dangling,
                    "missing_reference",
                    (
                        f"{link.canonical_field} value {link.normalized_value!r} does not match "
                        f"a {link.target_entity} identifier in this dataset.{formula}"
                    ),
                    sheet_name=link.sheet_name,
                    source_row=link.source_row,
                    field_name=link.source_field,
                    target_entity=link.target_entity,
                    target_identifier=link.normalized_value,
                )
            )
        elif link.status == "target_absent":
            issues.append(
                _issue(
                    policy.dangling,
                    "reference_target_not_in_dataset",
                    (
                        f"No {link.target_entity} identifier is mapped in this dataset, so "
                        f"{link.canonical_field} value {link.normalized_value!r} cannot be resolved."
                        f"{formula}"
                    ),
                    sheet_name=link.sheet_name,
                    source_row=link.source_row,
                    field_name=link.source_field,
                    target_entity=link.target_entity,
                    target_identifier=link.normalized_value,
                )
            )
        elif link.status == "ambiguous":
            issues.append(
                _issue(
                    Severity.ERROR.value,
                    "ambiguous_reference",
                    (
                        f"{link.canonical_field} value {link.normalized_value!r} matches more than "
                        f"one {link.target_entity} row.{formula}"
                    ),
                    sheet_name=link.sheet_name,
                    source_row=link.source_row,
                    field_name=link.source_field,
                    target_entity=link.target_entity,
                    target_identifier=link.normalized_value,
                )
            )
    return issues


def _cardinality_violations(
    links: list[ResolvedLink],
    policies: dict[int, _FieldPolicy],
) -> list[ResolvedIssue]:
    grouped: dict[tuple[str, str, str, str], list[ResolvedLink]] = {}
    for link in links:
        policy = policies.get(id(link))
        if policy is None or policy.cardinality != "one_to_one" or not link.normalized_value:
            continue
        key = (
            link.source_entity or "",
            link.canonical_field,
            link.target_entity,
            link.normalized_value,
        )
        grouped.setdefault(key, []).append(link)
    issues: list[ResolvedIssue] = []
    for group in grouped.values():
        if len(group) < 2:
            continue
        for link in group:
            issues.append(
                _issue(
                    Severity.ERROR.value,
                    "cardinality_violation",
                    (
                        f"{link.canonical_field} value {link.normalized_value!r} is repeated across "
                        f"{link.source_entity} rows. A one-to-one relationship allows it once."
                    ),
                    sheet_name=link.sheet_name,
                    source_row=link.source_row,
                    field_name=link.source_field,
                    target_entity=link.target_entity,
                    target_identifier=link.normalized_value,
                )
            )
    return issues


def _formula_suffix(link: ResolvedLink) -> str:
    return _FORMULA_NOTE if link.formula else ""


def _manager_cycles(links: list[ResolvedLink], index: _Index, registry: Registry) -> list[ResolvedIssue]:
    edges: dict[str, str] = {}
    locations: dict[str, ResolvedLink] = {}
    for link in links:
        if link.canonical_field != "manager_id" or link.source_entity != "employee":
            continue
        if link.status != "resolved" or not link.source_identifier or not link.target_source_identifier:
            continue
        if len(index.hits.get(("employee", link.source_identifier), [])) != 1:
            continue
        edges[link.source_identifier] = link.target_source_identifier
        locations[link.source_identifier] = link
    issues: list[ResolvedIssue] = []
    severity = _rule_severity(registry, "employee", "manager_cycle", Severity.ERROR.value)
    for cycle in _record_cycles(edges):
        rendered = ", ".join(cycle)
        for identifier in cycle:
            link = locations.get(identifier)
            if link is None:
                continue
            issues.append(
                _issue(
                    severity,
                    "manager_cycle",
                    f"The reporting chain loops through {rendered}.",
                    sheet_name=link.sheet_name,
                    source_row=link.source_row,
                    field_name=link.source_field,
                    target_entity="employee",
                    target_identifier=link.target_source_identifier,
                )
            )
    return issues


def _level_inversions(links: list[ResolvedLink], rows: list[_Row], registry: Registry) -> list[ResolvedIssue]:
    issues: list[ResolvedIssue] = []
    severity = _rule_severity(registry, "employee", "manager_level_inversion", Severity.WARNING.value)
    for link in links:
        if (
            link.canonical_field != "manager_id"
            or link.source_entity != "employee"
            or link.status != "resolved"
            or link.target_sheet is None
            or link.target_source_row is None
        ):
            continue
        report = _level_number(_value_at(rows, link.sheet_name, link.source_row, "job_level"))
        manager = _level_number(_value_at(rows, link.target_sheet, link.target_source_row, "job_level"))
        if report is None or manager is None or manager <= report:
            continue
        issues.append(
            _issue(
                severity,
                "manager_level_inversion",
                (
                    f"Manager {link.target_source_identifier} is L{manager}, which is less senior "
                    f"than report {link.source_identifier} at L{report}. "
                    "L1 is the most senior level and L10 is the least senior."
                ),
                sheet_name=link.sheet_name,
                source_row=link.source_row,
                field_name=link.source_field,
                target_entity="employee",
                target_identifier=link.target_source_identifier,
            )
        )
    return issues


def _leadership(rows: list[_Row], registry: Registry) -> list[ResolvedIssue]:
    missing_severity = _rule_severity(
        registry,
        "employee",
        "department_leader_missing_department",
        Severity.ERROR.value,
    )
    multiple_severity = _rule_severity(
        registry,
        "employee",
        "multiple_department_leaders",
        Severity.WARNING.value,
    )
    groups: dict[str, list[_Row]] = {}
    issues: list[ResolvedIssue] = []
    for row in rows:
        if row.entity != "employee" or "is_department_leader" not in row.values:
            continue
        flag = _boolean(row.values["is_department_leader"])
        if flag is not True:
            continue
        if "department" not in row.values:
            continue
        department = row.values["department"].strip()
        if not department:
            issues.append(
                _issue(
                    missing_severity,
                    "department_leader_missing_department",
                    "A department leader has no department.",
                    sheet_name=row.sheet_name,
                    source_row=row.source_row,
                    field_name=row.sources.get("is_department_leader"),
                    target_entity="employee",
                    target_identifier=_token(row.values.get("employee_id", "")),
                )
            )
            continue
        if not _counts_as_active(row):
            continue
        groups.setdefault(department, []).append(row)
    for department, leaders in groups.items():
        if len(leaders) < 2:
            continue
        for row in leaders:
            issues.append(
                _issue(
                    multiple_severity,
                    "multiple_department_leaders",
                    f"Department {department!r} has more than one active leader.",
                    sheet_name=row.sheet_name,
                    source_row=row.source_row,
                    field_name=row.sources.get("is_department_leader"),
                    target_entity="employee",
                    target_identifier=_token(row.values.get("employee_id", "")),
                )
            )
    return issues


def _dependencies(
    mapped: dict[str, dict[str, ConfirmedField]],
    registry: Registry,
    specs: Sequence[RelationshipSpec] | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[tuple[str, ...], ...], tuple[str, ...]]:
    nodes: set[str] = set()
    edges: set[tuple[str, str]] = set()
    self_refs: set[str] = set()
    for fields in mapped.values():
        if not fields:
            continue
        entity_key = next(iter(fields.values())).canonical_entity
        if not entity_key:
            continue
        entity = _entity(registry, entity_key)
        if entity is None:
            continue
        if entity.primary_field().name in fields:
            nodes.add(entity_key)
        if specs is not None:
            continue
        for relationship in entity.relationships:
            if relationship.field not in fields:
                continue
            if relationship.target_entity == entity_key:
                self_refs.add(f"{entity_key}.{relationship.field}")
                nodes.add(entity_key)
                continue
            nodes.add(entity_key)
            nodes.add(relationship.target_entity)
            edges.add((relationship.target_entity, entity_key))
    if specs is not None:
        for spec in specs:
            if spec.referenced_entity == spec.fk_entity:
                self_refs.add(f"{spec.fk_entity}.{spec.fk_field}")
                nodes.add(spec.fk_entity)
                continue
            nodes.add(spec.fk_entity)
            nodes.add(spec.referenced_entity)
            edges.add((spec.referenced_entity, spec.fk_entity))
    rank = {entity.key: position for position, entity in enumerate(registry.entities)}
    ordered_nodes = sorted(nodes, key=lambda key: (rank.get(key, len(rank)), key))
    edge_list = sorted(edges)
    cycles = tuple(
        tuple(sorted(component))
        for component in _strongly_connected(ordered_nodes, edge_list)
        if len(component) > 1
    )
    cycle_nodes = {entity for component in cycles for entity in component}
    blocked = _blocked(ordered_nodes, edge_list, cycle_nodes)
    placeable = [node for node in ordered_nodes if node not in cycle_nodes and node not in blocked]
    placeable_edges = [
        (parent, child)
        for parent, child in edge_list
        if parent in placeable and child in placeable
    ]
    order = tuple(_topological(placeable, placeable_edges, rank))
    return order, tuple(sorted(self_refs)), cycles, tuple(sorted(blocked))


def _blocked(nodes: list[str], edges: list[tuple[str, str]], cycle_nodes: set[str]) -> set[str]:
    children: dict[str, list[str]] = {node: [] for node in nodes}
    for parent, child in edges:
        children[parent].append(child)
    blocked: set[str] = set()
    stack = list(cycle_nodes)
    seen = set(cycle_nodes)
    while stack:
        node = stack.pop()
        for child in children.get(node, []):
            if child in seen:
                continue
            seen.add(child)
            stack.append(child)
            if child not in cycle_nodes:
                blocked.add(child)
    return blocked


def _dependency_issues(
    cycles: tuple[tuple[str, ...], ...],
    blocked: tuple[str, ...],
) -> list[ResolvedIssue]:
    issues: list[ResolvedIssue] = []
    for cycle in cycles:
        rendered = ", ".join(cycle)
        issues.append(
            _issue(
                Severity.WARNING.value,
                "cyclic_entity_dependency",
                f"Entities {rendered} reference each other, so they have no safe import order.",
            )
        )
    for entity in blocked:
        issues.append(
            _issue(
                Severity.WARNING.value,
                "entity_dependency_blocked",
                f"{entity} depends on a cyclic import dependency and cannot be ordered.",
                target_entity=entity,
            )
        )
    return issues


def _strongly_connected(nodes: list[str], edges: list[tuple[str, str]]) -> list[list[str]]:
    adjacency: dict[str, list[str]] = {node: [] for node in nodes}
    for parent, child in edges:
        adjacency.setdefault(parent, []).append(child)
        adjacency.setdefault(child, [])
    index = 0
    indexes: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    stacked: set[str] = set()
    components: list[list[str]] = []

    def visit(node: str) -> None:
        nonlocal index
        indexes[node] = index
        low[node] = index
        index += 1
        stack.append(node)
        stacked.add(node)
        for nxt in adjacency.get(node, []):
            if nxt not in indexes:
                visit(nxt)
                low[node] = min(low[node], low[nxt])
            elif nxt in stacked:
                low[node] = min(low[node], indexes[nxt])
        if low[node] == indexes[node]:
            component: list[str] = []
            while True:
                item = stack.pop()
                stacked.remove(item)
                component.append(item)
                if item == node:
                    break
            components.append(component)

    for node in nodes:
        if node not in indexes:
            visit(node)
    return components


def _topological(nodes: list[str], edges: list[tuple[str, str]], rank: dict[str, int]) -> list[str]:
    incoming = {node: 0 for node in nodes}
    children: dict[str, list[str]] = {node: [] for node in nodes}
    for parent, child in edges:
        if parent == child:
            continue
        children[parent].append(child)
        incoming[child] = incoming.get(child, 0) + 1

    def sort_key(node: str) -> tuple[int, str]:
        return (rank.get(node, len(rank)), node)

    ready = sorted((node for node, count in incoming.items() if count == 0), key=sort_key)
    ordered: list[str] = []
    while ready:
        node = ready.pop(0)
        ordered.append(node)
        released: list[str] = []
        for child in children[node]:
            incoming[child] -= 1
            if incoming[child] == 0:
                released.append(child)
        ready.extend(released)
        ready.sort(key=sort_key)
    return ordered


def _record_cycles(edges: dict[str, str]) -> list[tuple[str, ...]]:
    color: dict[str, int] = {node: 0 for node in edges}
    found: list[tuple[str, ...]] = []
    seen: set[tuple[str, ...]] = set()

    def visit(node: str, stack: list[str]) -> None:
        color[node] = 1
        stack.append(node)
        nxt = edges.get(node)
        if nxt is not None and nxt in color:
            if color[nxt] == 1:
                start = stack.index(nxt)
                cycle = stack[start:]
                pivot = min(range(len(cycle)), key=lambda item: cycle[item])
                rotated = tuple(cycle[pivot:] + cycle[:pivot])
                if rotated not in seen:
                    seen.add(rotated)
                    found.append(rotated)
            elif color[nxt] == 0:
                visit(nxt, stack)
        stack.pop()
        color[node] = 2

    for node in sorted(color):
        if color[node] == 0:
            visit(node, [])
    return found


def _value_at(rows: list[_Row], sheet_name: str, source_row: int, field_name: str) -> str | None:
    for row in rows:
        if row.sheet_name == sheet_name and row.source_row == source_row:
            return row.values.get(field_name)
    return None


def _counts_as_active(row: _Row) -> bool:
    if "employment_status" not in row.values:
        return True
    return row.values["employment_status"].strip().casefold() == "active"


def _evidence(
    candidates: tuple[CandidateEvidence, ...] | list[CandidateEvidence],
    sheet_name: str,
    source_field: str,
    target_entity: str,
    mapped: dict[str, dict[str, ConfirmedField]],
    registry: Registry,
) -> dict[str, object] | None:
    primary_headers = {
        sheet: fields[entity.primary_field().name].source_field
        for sheet, fields in mapped.items()
        if (entity := _entity(registry, next(iter(fields.values())).canonical_entity or "")) is not None
        and entity.key == target_entity
        and entity.primary_field().name in fields
    }
    matches: list[CandidateEvidence] = []
    for candidate in candidates:
        if candidate.left_sheet != sheet_name or candidate.left_column != source_field:
            continue
        if primary_headers.get(candidate.right_sheet) != candidate.right_column:
            continue
        matches.append(candidate)
    if not matches:
        return None
    best = max(matches, key=lambda item: (item.overlap_count, item.left_coverage, item.right_sheet))
    return {
        "left_column": best.left_column,
        "right_column": best.right_column,
        "right_sheet": best.right_sheet,
        "overlap_count": best.overlap_count,
        "left_coverage": best.left_coverage,
        "right_coverage": best.right_coverage,
    }


def _entity(registry: Registry, key: str) -> CanonicalEntity | None:
    try:
        return registry.entity_for(key)
    except KeyError:
        return None


def _rule_severity(registry: Registry, entity_key: str, code: str, default: str) -> str:
    entity = _entity(registry, entity_key)
    if entity is None:
        return default
    for rule in entity.rules:
        if rule.code == code:
            return rule.severity.value
    return default


def _token(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return cleaned


def _level_number(value: str | None) -> int | None:
    if value is None:
        return None
    match = _LEVEL.fullmatch(value.strip())
    if match is None:
        return None
    return int(match.group(1))


def _boolean(value: str) -> bool | None:
    cleaned = value.strip().casefold()
    if cleaned in _TRUE:
        return True
    if cleaned in _FALSE:
        return False
    return None


def _issue(
    severity: str,
    code: str,
    message: str,
    *,
    sheet_name: str | None = None,
    source_row: int | None = None,
    field_name: str | None = None,
    target_entity: str | None = None,
    target_identifier: str | None = None,
) -> ResolvedIssue:
    return ResolvedIssue(
        severity=severity,
        code=code,
        message=message,
        sheet_name=sheet_name,
        source_row=source_row,
        field_name=field_name,
        target_entity=target_entity,
        target_identifier=target_identifier,
    )


def _counts(links: list[ResolvedLink]) -> dict[str, int]:
    names = {
        "resolved": "resolved_count",
        "missing": "missing_count",
        "ambiguous": "ambiguous_count",
        "empty": "empty_count",
        "target_absent": "target_absent_count",
    }
    counts = {name: 0 for name in names.values()}
    for link in links:
        slot = names.get(link.status)
        if slot is not None:
            counts[slot] += 1
    return counts


def _issue_key(issue: ResolvedIssue) -> tuple:
    return (
        issue.sheet_name or "",
        -1 if issue.source_row is None else issue.source_row,
        issue.field_name or "",
        issue.code,
        issue.target_identifier or "",
    )


def _link_key(link: ResolvedLink) -> tuple:
    return (link.sheet_name, link.source_row, link.canonical_field)

