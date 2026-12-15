"""Validation that reports problems and leaves source cells unchanged."""

from collections import Counter
from collections.abc import Mapping, Sequence

from relay.models.enums import IssueSeverity
from relay.structured.profile import ColumnProfile, IssueDraft, parse_number, parse_temporal
from relay.structured.semantics import ROLE_BY_NAME, SemanticAssignment, entity_domain

CURRENCY_CODES = frozenset(
    {"USD", "EUR", "GBP", "AED", "INR", "SAR", "CAD", "AUD", "JPY", "CHF", "SGD", "QAR", "KWD", "BHD", "OMR"}
)
CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR"}
DATA_ISSUE_CODES = frozenset(
    {
        "invalid_date",
        "invalid_number",
        "missing_required",
        "duplicate_record",
        "inconsistent_currency",
        "unexpected_type",
        "ambiguous_date_format",
        "duplicate_semantic_role",
        "referential_integrity",
    }
)


def validate_sheet(
    columns: list[ColumnProfile],
    assignments: list[SemanticAssignment],
    *,
    sheet_name: str | None = None,
    references: Mapping[str, frozenset[str]] | None = None,
) -> list[IssueDraft]:
    issues: list[IssueDraft] = []
    issues.extend(_duplicate_roles(assignments))
    issues.extend(_ambiguous_dates(columns, assignments))
    row_count = len(columns[0].values) if columns else 0
    rows = [tuple(column.values[index] for column in columns) for index in range(row_count)]
    seen_rows: dict[tuple[str, ...], int] = {}
    domain, _confidence = entity_domain(sheet_name, assignments)
    key_rows = _entity_key_ordinals(assignments, domain)
    required_ordinals = {
        index
        for index, assignment in enumerate(assignments)
        if _required_on_sheet(assignment, index in set(key_rows))
    }
    seen_keys: dict[int, dict[str, int]] = {ordinal: {} for ordinal in key_rows}

    for row_index, row in enumerate(rows):
        previous = seen_rows.get(row)
        if previous is not None and any(cell.strip() for cell in row):
            issues.append(
                IssueDraft(
                    IssueSeverity.WARNING.value,
                    "duplicate_record",
                    f"Row {_sheet_row(row_index)} duplicates row {_sheet_row(previous)}.",
                    row_index=row_index,
                )
            )
        else:
            seen_rows[row] = row_index
        for ordinal in key_rows:
            value = row[ordinal]
            if not value.strip() or previous is not None:
                continue
            earlier = seen_keys[ordinal].get(value)
            if earlier is None:
                seen_keys[ordinal][value] = row_index
                continue
            role = ROLE_BY_NAME[assignments[ordinal].role or ""]
            issues.append(
                IssueDraft(
                    IssueSeverity.ERROR.value,
                    "duplicate_record",
                    f"{role.label} “{_short(value)}” is also used on row {_sheet_row(earlier)} with different values.",
                    column_ordinal=ordinal,
                    row_index=row_index,
                    source_value=value,
                )
            )
        for ordinal, column in enumerate(columns):
            issues.extend(
                _cell_issues(
                    column,
                    assignments[ordinal],
                    row[ordinal],
                    row_index,
                    enforce_required=ordinal in required_ordinals,
                )
            )

    issues.extend(_currency_issues(columns, assignments, rows))
    issues.extend(_referential_issues(columns, assignments, domain, rows, references))
    return issues


def _cell_issues(
    column: ColumnProfile,
    assignment: SemanticAssignment,
    value: str,
    row_index: int,
    *,
    enforce_required: bool,
) -> list[IssueDraft]:
    role = ROLE_BY_NAME.get(assignment.role or "")
    if not value.strip():
        if enforce_required and role is not None:
            return [
                IssueDraft(
                    IssueSeverity.ERROR.value,
                    "missing_required",
                    f"{role.label} is missing on row {_sheet_row(row_index)}.",
                    column_ordinal=column.ordinal,
                    row_index=row_index,
                    source_value=value,
                )
            ]
        return []
    expected = _expected_kind(column, role.expected_type if role is not None else None)
    if expected == "date" and parse_temporal(value, column.date_format or "mdy") is None:
        return [_cell(column, row_index, value, "invalid_date", f"{_label(column, role)} “{_short(value)}” is not a valid date.")]
    if expected == "number" and parse_number(value) is None:
        return [_cell(column, row_index, value, "invalid_number", f"{_label(column, role)} “{_short(value)}” is not a valid number.")]
    if expected == "currency" and normalize_currency(value) is None:
        return [
            _cell(
                column,
                row_index,
                value,
                "unexpected_type",
                f"{_label(column, role)} “{_short(value)}” is not a known currency code or symbol.",
            )
        ]
    if expected == "boolean" and value.strip().lower() not in {"true", "false", "yes", "no"}:
        return [
            _cell(
                column,
                row_index,
                value,
                "unexpected_type",
                f"{_label(column, role)} “{_short(value)}” is not a boolean value.",
            )
        ]
    return []


def _currency_issues(
    columns: list[ColumnProfile],
    assignments: list[SemanticAssignment],
    rows: list[tuple[str, ...]],
) -> list[IssueDraft]:
    issues: list[IssueDraft] = []
    currency_ordinals = [
        index
        for index, assignment in enumerate(assignments)
        if (role := ROLE_BY_NAME.get(assignment.role or "")) is not None and role.expected_type == "currency"
    ]
    amount_ordinals = [
        index
        for index, assignment in enumerate(assignments)
        if (role := ROLE_BY_NAME.get(assignment.role or "")) is not None and role.expected_type == "decimal"
    ]
    for ordinal in currency_ordinals:
        values = [value for value in columns[ordinal].values if value.strip()]
        normalized = [code for value in values if (code := normalize_currency(value)) is not None]
        raw_forms = sorted({value.strip() for value in values if normalize_currency(value) is not None})
        codes = sorted(set(normalized))
        if len(codes) > 1:
            issues.append(
                IssueDraft(
                    IssueSeverity.WARNING.value,
                    "inconsistent_currency",
                    f"{columns[ordinal].source_name} uses more than one currency: {', '.join(codes)}.",
                    column_ordinal=ordinal,
                )
            )
        elif len({form.upper() for form in raw_forms}) == 1 and len({form for form in raw_forms}) > 1:
            issues.append(
                IssueDraft(
                    IssueSeverity.WARNING.value,
                    "inconsistent_currency",
                    f"{columns[ordinal].source_name} uses inconsistent formatting: {', '.join(raw_forms)}.",
                    column_ordinal=ordinal,
                )
            )
    embedded: Counter[str] = Counter()
    for row in rows:
        for ordinal in amount_ordinals:
            code = _embedded_currency(row[ordinal])
            if code is not None:
                embedded[code] += 1
    if len(embedded) > 1 and not currency_ordinals:
        issues.append(
            IssueDraft(
                IssueSeverity.WARNING.value,
                "inconsistent_currency",
                f"Amount cells use more than one currency symbol: {', '.join(sorted(embedded))}.",
            )
        )
    if currency_ordinals and amount_ordinals:
        currency_ordinal = currency_ordinals[0]
        amount_ordinal = amount_ordinals[0]
        for row_index, row in enumerate(rows):
            code = normalize_currency(row[currency_ordinal])
            symbol = _embedded_currency(row[amount_ordinal])
            if code is not None and symbol is not None and code != symbol:
                issues.append(
                    IssueDraft(
                        IssueSeverity.ERROR.value,
                        "inconsistent_currency",
                        f"Row {_sheet_row(row_index)} uses {symbol} in the amount and {code} in the currency column.",
                        column_ordinal=amount_ordinal,
                        row_index=row_index,
                        source_value=row[amount_ordinal],
                    )
                )
    return issues


def _duplicate_roles(assignments: list[SemanticAssignment]) -> list[IssueDraft]:
    counts: Counter[str] = Counter(item.role for item in assignments if item.role is not None)
    issues: list[IssueDraft] = []
    for role_name, count in counts.items():
        if count < 2:
            continue
        role = ROLE_BY_NAME[role_name]
        issues.append(
            IssueDraft(
                IssueSeverity.WARNING.value,
                "duplicate_semantic_role",
                f"{role.label} was inferred for {count} columns. Each column was kept.",
            )
        )
    return issues


def _ambiguous_dates(columns: list[ColumnProfile], assignments: list[SemanticAssignment]) -> list[IssueDraft]:
    issues: list[IssueDraft] = []
    for column, assignment in zip(columns, assignments, strict=True):
        role = ROLE_BY_NAME.get(assignment.role or "")
        expects_date = (role is not None and role.expected_type == "date") or column.inferred_type in {"date", "datetime"}
        if not expects_date or column.date_format not in {"mdy", "dmy"}:
            continue
        if not any(_is_ambiguous_slash(value) for value in column.values):
            continue
        reading = "month-first" if column.date_format == "mdy" else "day-first"
        issues.append(
            IssueDraft(
                IssueSeverity.WARNING.value,
                "ambiguous_date_format",
                f"Some values in {column.source_name} can be read as month-first or day-first. "
                f"{reading.capitalize()} was used for ranges only. Source values were not changed.",
                column_ordinal=column.ordinal,
            )
        )
    return issues


def _entity_key_ordinals(assignments: list[SemanticAssignment], domain: str | None) -> list[int]:
    """Identifier columns that are the key of this sheet's own entity.

    A repeated foreign key, an ordinary repeated value, or an identifier whose
    entity has not been established is not required to be unique.
    """

    if domain is None:
        return []
    ordinals: list[int] = []
    for index, assignment in enumerate(assignments):
        role = ROLE_BY_NAME.get(assignment.role or "")
        if role is not None and role.identifies and domain in role.domains:
            ordinals.append(index)
    return ordinals


def _foreign_key_ordinals(assignments: list[SemanticAssignment], domain: str | None) -> list[int]:
    if domain is None:
        return []
    ordinals: list[int] = []
    for index, assignment in enumerate(assignments):
        role = ROLE_BY_NAME.get(assignment.role or "")
        if role is None or not role.identifies or domain in role.domains:
            continue
        ordinals.append(index)
    return ordinals


def _required_on_sheet(assignment: SemanticAssignment, is_entity_key: bool) -> bool:
    role = ROLE_BY_NAME.get(assignment.role or "")
    if role is None or not role.required:
        return False
    if role.identifies:
        return is_entity_key
    return True


def collect_reference_keys(
    sheets: Sequence[tuple[str, Sequence[ColumnProfile], Sequence[SemanticAssignment]]],
) -> dict[str, frozenset[str]]:
    """Populated entity-key values that can be used as a referential check.

    A role is a reference target only when every sheet that owns it has a
    unique, non-null key. Otherwise the relationship is not verified.
    """

    grouped: dict[str, set[str]] = {}
    blocked: set[str] = set()
    for sheet_name, columns, assignments in sheets:
        domain, _confidence = entity_domain(sheet_name, list(assignments))
        if domain is None:
            continue
        for column, assignment in zip(columns, assignments, strict=True):
            role = ROLE_BY_NAME.get(assignment.role or "")
            if role is None or not role.identifies or domain not in role.domains:
                continue
            if column.duplicate_count > 0 or column.null_count > 0:
                blocked.add(role.name)
                continue
            values = {value.strip() for value in column.values if value.strip()}
            if not values:
                blocked.add(role.name)
                continue
            grouped.setdefault(role.name, set()).update(values)
    for role_name in blocked:
        grouped.pop(role_name, None)
    return {role_name: frozenset(values) for role_name, values in grouped.items()}


def _referential_issues(
    columns: list[ColumnProfile],
    assignments: list[SemanticAssignment],
    domain: str | None,
    rows: list[tuple[str, ...]],
    references: Mapping[str, frozenset[str]] | None,
) -> list[IssueDraft]:
    if not references or domain is None:
        return []
    issues: list[IssueDraft] = []
    for ordinal in _foreign_key_ordinals(assignments, domain):
        role = ROLE_BY_NAME[assignments[ordinal].role or ""]
        allowed = references.get(role.name)
        if not allowed:
            continue
        missing: dict[str, tuple[int, int]] = {}
        for row_index, row in enumerate(rows):
            value = row[ordinal].strip()
            if not value or value in allowed:
                continue
            first_row, count = missing.get(value, (row_index, 0))
            missing[value] = (first_row, count + 1)
        for value, (first_row, count) in missing.items():
            extra = f" ({count} rows)" if count > 1 else ""
            issues.append(
                IssueDraft(
                    IssueSeverity.WARNING.value,
                    "referential_integrity",
                    f"{role.label} “{_short(value)}” does not match a {role.label} in the related sheet"
                    f"{extra}. First seen on row {_sheet_row(first_row)}.",
                    column_ordinal=ordinal,
                    row_index=first_row,
                    source_value=value,
                )
            )
    return issues


def _expected_kind(column: ColumnProfile, expected_type: str | None) -> str | None:
    if expected_type == "date":
        return "date"
    if expected_type == "decimal":
        return "number"
    if expected_type == "currency":
        return "currency"
    if expected_type in {"identifier", "text"}:
        return None
    if column.inferred_type in {"date", "datetime"}:
        return "date"
    if column.inferred_type in {"integer", "decimal"}:
        return "number"
    if column.inferred_type == "boolean":
        return "boolean"
    return None


def normalize_currency(value: str) -> str | None:
    raw = value.strip()
    if not raw:
        return None
    if raw in CURRENCY_SYMBOLS:
        return CURRENCY_SYMBOLS[raw]
    upper = raw.upper()
    if upper in CURRENCY_CODES:
        return upper
    return None


def _embedded_currency(value: str) -> str | None:
    for symbol, code in CURRENCY_SYMBOLS.items():
        if symbol in value:
            return code
    return None


def _is_ambiguous_slash(value: str) -> bool:
    from relay.structured.profile import slash_parts

    parts = slash_parts(value)
    if parts is None:
        return False
    first, second, _year = parts
    return first <= 12 and second <= 12


def _cell(column: ColumnProfile, row_index: int, value: str, code: str, message: str) -> IssueDraft:
    return IssueDraft(
        IssueSeverity.ERROR.value,
        code,
        message,
        column_ordinal=column.ordinal,
        row_index=row_index,
        source_value=value,
    )


def _label(column: ColumnProfile, role) -> str:
    if role is not None:
        return role.label
    return column.source_name


def _sheet_row(row_index: int) -> int:
    return row_index + 2


def _short(value: str) -> str:
    text = value.strip()
    if len(text) <= 80:
        return text
    return f"{text[:77]}..."
