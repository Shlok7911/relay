"""Column statistics for one parsed sheet. Source text is not rewritten."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from relay.structured.parse import ParsedSheet

SAMPLE_LIMIT = 5
_TYPE_SHARE = 0.8


@dataclass(frozen=True)
class IssueDraft:
    severity: str
    code: str
    message: str
    column_ordinal: int | None = None
    row_index: int | None = None
    source_value: str | None = None


@dataclass(frozen=True)
class ColumnProfile:
    ordinal: int
    source_name: str
    values: tuple[str, ...]
    inferred_type: str
    null_count: int
    distinct_count: int
    duplicate_count: int
    sample_values: tuple[str, ...]
    min_value: str | None
    max_value: str | None
    date_format: str | None


@dataclass(frozen=True)
class SheetProfile:
    name: str
    position: int
    columns: tuple[ColumnProfile, ...]
    row_count: int
    blank_row_count: int
    is_empty: bool
    issues: tuple[IssueDraft, ...]


def profile_sheet(sheet: ParsedSheet, position: int) -> SheetProfile:
    if not _has_values(sheet.rows) and not sheet.formula_positions:
        return SheetProfile(
            name=sheet.name,
            position=position,
            columns=(),
            row_count=0,
            blank_row_count=0,
            is_empty=True,
            issues=(
                IssueDraft(
                    "warning",
                    "empty_sheet",
                    f"Sheet “{sheet.name}” has no values.",
                ),
            ),
        )

    width = max(len(row) for row in sheet.rows)
    header = sheet.rows[0] if sheet.rows else ()
    names, header_issues = _header_names(sheet.name, header, width)
    data_rows = tuple(_pad(row, width) for row in sheet.rows[1:])
    short_rows = sum(1 for row in sheet.rows[1:] if len(row) < width)
    blank_rows = sum(1 for row in data_rows if not any(cell.strip() for cell in row))
    columns = tuple(
        _profile_column(ordinal, names[ordinal], tuple(row[ordinal] for row in data_rows))
        for ordinal in range(width)
    )
    issues = list(header_issues)
    if short_rows:
        issues.append(
            IssueDraft(
                "warning",
                "short_row",
                f"{_count(short_rows, 'row', 'rows')} in “{sheet.name}” "
                f"{'is' if short_rows == 1 else 'are'} shorter than the header. "
                "Missing cells are stored as empty and the original cells are unchanged.",
            )
        )
    if blank_rows:
        issues.append(
            IssueDraft(
                "warning",
                "blank_row",
                f"{_count(blank_rows, 'blank row', 'blank rows')} in “{sheet.name}” "
                f"{'was' if blank_rows == 1 else 'were'} kept.",
            )
        )
    formula_count = len(sheet.formula_positions)
    if formula_count:
        issues.append(
            IssueDraft(
                "warning",
                "formula_not_evaluated",
                f"{_count(formula_count, 'formula', 'formulas')} in “{sheet.name}” "
                f"{'was' if formula_count == 1 else 'were'} stored as text and not evaluated.",
            )
        )
    if not data_rows or not _has_values(data_rows):
        issues.append(
            IssueDraft(
                "warning",
                "empty_sheet",
                f"Sheet “{sheet.name}” has no data rows.",
            )
        )
    return SheetProfile(
        name=sheet.name,
        position=position,
        columns=columns,
        row_count=len(data_rows),
        blank_row_count=blank_rows,
        is_empty=not data_rows or not _has_values(data_rows),
        issues=tuple(issues),
    )


def _header_names(sheet_name: str, header: tuple[str, ...], width: int) -> tuple[list[str], list[IssueDraft]]:
    names: list[str] = []
    issues: list[IssueDraft] = []
    seen: dict[str, int] = {}
    for ordinal in range(width):
        raw = header[ordinal].strip() if ordinal < len(header) else ""
        if not raw:
            name = f"column_{ordinal + 1}"
            issues.append(
                IssueDraft(
                    "warning",
                    "missing_header",
                    f"Column {ordinal + 1} in “{sheet_name}” has no header. It is shown as {name}.",
                    column_ordinal=ordinal,
                )
            )
        else:
            name = raw
        if name in seen:
            issues.append(
                IssueDraft(
                    "warning",
                    "duplicate_column_name",
                    f"Header “{name}” is used by more than one column in “{sheet_name}”. Both columns were kept.",
                    column_ordinal=ordinal,
                )
            )
        seen[name] = ordinal
        names.append(name)
    return names, issues


def _profile_column(ordinal: int, source_name: str, values: tuple[str, ...]) -> ColumnProfile:
    populated = [value for value in values if value.strip()]
    null_count = len(values) - len(populated)
    distinct = list(dict.fromkeys(populated))
    seen: set[str] = set()
    duplicate_count = 0
    for value in populated:
        if value in seen:
            duplicate_count += 1
        else:
            seen.add(value)
    inferred, date_format = _infer_type(populated)
    minimum, maximum = _range_for(populated, inferred, date_format)
    return ColumnProfile(
        ordinal=ordinal,
        source_name=source_name,
        values=values,
        inferred_type=inferred,
        null_count=null_count,
        distinct_count=len(distinct),
        duplicate_count=duplicate_count,
        sample_values=tuple(distinct[:SAMPLE_LIMIT]),
        min_value=minimum,
        max_value=maximum,
        date_format=date_format,
    )


def _infer_type(populated: list[str]) -> tuple[str, str | None]:
    if not populated:
        return "unknown", None
    kinds = [_classify(value) for value in populated]
    date_format = _resolve_date_format(populated)
    if date_format is not None and _share(kinds, {"date", "datetime", "ambiguous_date"}) >= _TYPE_SHARE:
        if any(kind == "datetime" for kind in kinds):
            return "datetime", date_format
        return "date", date_format
    if all(kind == "boolean" for kind in kinds):
        return "boolean", None
    numeric = {"integer", "decimal"}
    if _share(kinds, numeric) >= _TYPE_SHARE:
        if any(kind == "decimal" for kind in kinds):
            return "decimal", None
        return "integer", None
    return "string", date_format


def _range_for(populated: list[str], inferred: str, date_format: str | None) -> tuple[str | None, str | None]:
    if inferred in {"integer", "decimal"}:
        numbers = [number for value in populated if (number := parse_number(value)) is not None]
        if not numbers:
            return None, None
        return _render_number(min(numbers)), _render_number(max(numbers))
    if inferred in {"date", "datetime"} and date_format is not None:
        parsed = [item for value in populated if (item := parse_temporal(value, date_format)) is not None]
        if not parsed:
            return None, None
        return min(parsed).isoformat(), max(parsed).isoformat()
    return None, None


def _share(kinds: list[str], accepted: set[str]) -> float:
    if not kinds:
        return 0
    return sum(kind in accepted for kind in kinds) / len(kinds)


def _classify(value: str) -> str:
    if parse_datetime(value) is not None:
        return "datetime"
    if parse_iso_or_named_date(value) is not None:
        return "date"
    if slash_parts(value) is not None:
        return "ambiguous_date"
    if value.strip().lower() in {"true", "false", "yes", "no"}:
        return "boolean"
    number = parse_number(value)
    if number is None:
        return "string"
    cleaned = _strip_numeric(value)
    if cleaned is not None and "." not in cleaned and "e" not in cleaned.lower():
        return "integer"
    return "decimal"


def _resolve_date_format(populated: list[str]) -> str | None:
    slash_rows = [parts for value in populated if (parts := slash_parts(value)) is not None]
    temporal = any(parse_datetime(value) is not None for value in populated)
    named = any(parse_iso_or_named_date(value) is not None for value in populated)
    if not slash_rows and not named and not temporal:
        return None
    if not slash_rows:
        return "datetime" if temporal else "iso"
    forced_mdy = False
    forced_dmy = False
    for month, day, _year in slash_rows:
        if month > 12 and day <= 12:
            forced_dmy = True
        elif day > 12 and month <= 12:
            forced_mdy = True
        elif month > 12 and day > 12:
            return None
    if forced_mdy and forced_dmy:
        return None
    if forced_dmy:
        return "dmy"
    return "mdy"


def parse_temporal(value: str, date_format: str) -> date | datetime | None:
    parsed_datetime = parse_datetime(value)
    if parsed_datetime is not None:
        return parsed_datetime
    named = parse_iso_or_named_date(value)
    if named is not None:
        return named
    parts = slash_parts(value)
    if parts is None:
        return None
    first, second, year = parts
    if date_format == "dmy":
        month, day = second, first
    else:
        month, day = first, second
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_datetime(value: str) -> datetime | None:
    text = value.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def parse_iso_or_named_date(value: str) -> date | None:
    text = value.strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d %b %Y", "%d-%b-%Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def slash_parts(value: str) -> tuple[int, int, int] | None:
    text = value.strip()
    pieces = text.replace("-", "/").split("/")
    if len(pieces) != 3 or any(not piece.isdigit() for piece in pieces):
        return None
    first, second, year = (int(piece) for piece in pieces)
    if year < 1000 or not (1 <= first <= 31 and 1 <= second <= 31):
        return None
    if len(pieces[0]) == 4:
        return None
    return first, second, year


def parse_number(value: str) -> Decimal | None:
    cleaned = _strip_numeric(value)
    if cleaned is None:
        return None
    try:
        return Decimal(cleaned)
    except ArithmeticError:
        return None


def _strip_numeric(value: str) -> str | None:
    raw = value.strip()
    if not raw:
        return None
    negative = False
    if raw.startswith("(") and raw.endswith(")") and len(raw) > 2:
        negative = True
        raw = raw[1:-1].strip()
    for symbol in ("$", "€", "£", "₹"):
        raw = raw.replace(symbol, "")
    raw = raw.replace(",", "").replace(" ", "")
    if raw.endswith("%") and raw.count("%") == 1:
        raw = raw[:-1]
    if not raw or any(character not in "0123456789.-" for character in raw):
        return None
    if raw.count(".") > 1 or raw.count("-") > 1:
        return None
    if "-" in raw and not raw.startswith("-"):
        return None
    if negative:
        raw = raw[1:] if raw.startswith("-") else f"-{raw}"
    return raw


def _render_number(value: Decimal) -> str:
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


def _pad(row: tuple[str, ...], width: int) -> tuple[str, ...]:
    if len(row) >= width:
        return row[:width]
    return row + tuple("" for _ in range(width - len(row)))


def _count(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def _has_values(rows: tuple[tuple[str, ...], ...]) -> bool:
    return any(cell.strip() for row in rows for cell in row)
