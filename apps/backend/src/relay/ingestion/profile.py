"""Column statistics and cross-column identifier hints.

Histograms describe the values that are present. A column is tagged as a
date or currency column only when a majority of its non-empty values match,
so one stray symbol does not relabel the column. Candidates are hints for
review. They do not create foreign keys.
"""

import re
from datetime import datetime

from relay.schemas.dataset import DiscoveredSheet
from relay.schemas.mapping import ColumnProfile, RelationshipCandidate, SheetProfile

SAMPLE_LIMIT = 20
MAJORITY = 0.5
MIN_LEFT_COVERAGE = 0.8
MIN_OVERLAP = 3
HIGH_UNIQUENESS = 0.9

_AMOUNT = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_NUMBER = re.compile(rf"^[+-]?{_AMOUNT}$")
_SYMBOL = r"[$€£]"
_CODE = r"USD|EUR|GBP|AUD|CAD|INR"
_CURRENCY = re.compile(
    rf"^(?:(?P<symbol>{_SYMBOL})|(?P<code>{_CODE}))\s*(?P<amount>{_AMOUNT})$"
    rf"|^(?P<amount_suffix>{_AMOUNT})\s*(?:(?P<symbol_suffix>{_SYMBOL})|(?P<code_suffix>{_CODE}))$",
    re.IGNORECASE,
)
_SLASH_DATE = re.compile(r"^(?P<first>\d{1,2})/(?P<second>\d{1,2})/(?P<year>\d{4})$")
_ISO_DATE = "%Y-%m-%d"
_ISO_DATETIME = "%Y-%m-%dT%H:%M:%S"
_BOOL = {"true", "false", "yes", "no"}
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./-]{0,63}$")
_MONTH_FORMATS = ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y")


def profile_sheets(sheets: tuple[DiscoveredSheet, ...] | list[DiscoveredSheet]) -> list[SheetProfile]:
    columns = [_profile_columns(sheet) for sheet in sheets]
    candidates = _candidates(sheets, columns)
    profiles: list[SheetProfile] = []
    for sheet, sheet_columns, sheet_candidates in zip(sheets, columns, candidates, strict=True):
        profiles.append(
            SheetProfile(
                sheet_name=sheet.name,
                row_count=len(sheet.rows),
                columns=tuple(sheet_columns),
                relationship_candidates=tuple(sheet_candidates),
            )
        )
    return profiles


def _profile_columns(sheet: DiscoveredSheet) -> list[ColumnProfile]:
    profiles: list[ColumnProfile] = []
    for ordinal, header in enumerate(sheet.headers):
        values = [row[ordinal].strip() if ordinal < len(row) else "" for row in sheet.rows]
        profiles.append(_profile_column(header, ordinal, values))
    return profiles


def _profile_column(header: str, ordinal: int, values: list[str]) -> ColumnProfile:
    row_count = len(values)
    present = [value for value in values if value]
    null_count = row_count - len(present)
    distinct = list(dict.fromkeys(present))
    null_ratio = null_count / row_count if row_count else 0.0
    distinct_ratio = len(distinct) / len(present) if present else 0.0
    date_counts, unambiguous_dates, date_matches = _date_histogram(present)
    currency_counts = _currency_histogram(present)
    date_share = date_matches / len(present) if present else 0.0
    currency_share = sum(currency_counts.values()) / len(present) if present else 0.0
    boolean_share = (
        sum(1 for value in present if value.casefold() in _BOOL) / len(present) if present else 0.0
    )
    date_formats: dict[str, int] = {}
    currencies: dict[str, int] = {}
    tags: list[str] = []
    if currency_share > MAJORITY and currency_share >= date_share:
        inferred: str | None = "currency"
        currencies = currency_counts
        tags.append("currency")
    elif date_share > MAJORITY:
        inferred = "datetime" if _ISO_DATETIME in date_counts else "date"
        date_formats = date_counts
    elif boolean_share > MAJORITY:
        inferred = "boolean"
    elif present and all(_NUMBER.fullmatch(value) for value in present):
        inferred = "decimal"
    elif present:
        inferred = "string"
    else:
        inferred = None
    if present and sum(1 for value in present if _EMAIL.fullmatch(value)) / len(present) > MAJORITY:
        tags.append("email")
    if _looks_like_identifier(present, distinct_ratio, null_ratio, inferred):
        tags.append("identifier")
    return ColumnProfile(
        source_name=header,
        ordinal=ordinal,
        inferred_type=inferred,
        null_count=null_count,
        null_ratio=null_ratio,
        distinct_count=len(distinct),
        distinct_ratio=distinct_ratio,
        min_value=_minimum(present, unambiguous_dates),
        max_value=_maximum(present, unambiguous_dates),
        date_formats=date_formats,
        currencies=currencies,
        sample_values=distinct[:SAMPLE_LIMIT],
        pattern_tags=tags,
    )


def _date_histogram(values: list[str]) -> tuple[dict[str, int], list[datetime], int]:
    counts: dict[str, int] = {}
    parsed: list[datetime] = []
    matched = 0
    ambiguous = False
    for value in values:
        formats = _date_formats(value)
        if not formats:
            continue
        matched += 1
        if len(formats) > 1:
            ambiguous = True
        else:
            parsed.append(datetime.strptime(value, formats[0]))
        for date_format in formats:
            counts[date_format] = counts.get(date_format, 0) + 1
    if ambiguous:
        parsed = []
    return counts, parsed, matched


def _date_formats(value: str) -> list[str]:
    iso = _iso_format(value)
    if iso is not None:
        return [iso]
    slash = _slash_formats(value)
    if slash:
        return slash
    for date_format in _MONTH_FORMATS:
        if _parses(value, date_format):
            return [date_format]
    return []


def _iso_format(value: str) -> str | None:
    if _parses(value, _ISO_DATE):
        return _ISO_DATE
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    if _parses(text, "%Y-%m-%dT%H:%M:%S%z") or _parses(value, _ISO_DATETIME):
        return _ISO_DATETIME
    if _parses(value, "%Y-%m-%d %H:%M:%S"):
        return _ISO_DATETIME
    return None


def _slash_formats(value: str) -> list[str]:
    match = _SLASH_DATE.fullmatch(value)
    if match is None:
        return []
    first = int(match.group("first"))
    second = int(match.group("second"))
    day_first = _parses(value, "%d/%m/%Y")
    month_first = _parses(value, "%m/%d/%Y")
    if first > 12 and day_first:
        return ["%d/%m/%Y"]
    if second > 12 and month_first:
        return ["%m/%d/%Y"]
    formats: list[str] = []
    if day_first:
        formats.append("%d/%m/%Y")
    if month_first:
        formats.append("%m/%d/%Y")
    return formats


def _parses(value: str, date_format: str) -> bool:
    try:
        datetime.strptime(value, date_format)
    except ValueError:
        return False
    return True


def _currency_histogram(values: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        key = _currency_key(value)
        if key is None:
            continue
        counts[key] = counts.get(key, 0) + 1
    return counts


def _currency_key(value: str) -> str | None:
    match = _CURRENCY.fullmatch(value.strip())
    if match is None:
        return None
    symbol = match.group("symbol") or match.group("symbol_suffix")
    if symbol:
        return symbol
    code = match.group("code") or match.group("code_suffix")
    return code.upper() if code else None


def _looks_like_identifier(
    present: list[str],
    distinct_ratio: float,
    null_ratio: float,
    inferred: str | None,
) -> bool:
    if inferred in {"date", "datetime", "currency", "boolean"} or not present:
        return False
    if distinct_ratio < HIGH_UNIQUENESS or null_ratio > 0.1:
        return False
    return all(_IDENTIFIER.fullmatch(value) and any(character.isdigit() for character in value) for value in present)


def _minimum(values: list[str], dates: list[datetime]) -> str | None:
    return _bound(values, dates, minimum=True)


def _maximum(values: list[str], dates: list[datetime]) -> str | None:
    return _bound(values, dates, minimum=False)


def _bound(values: list[str], dates: list[datetime], *, minimum: bool) -> str | None:
    if not values:
        return None
    amounts = [_amount(value) for value in values]
    if all(amount is not None for amount in amounts):
        chosen_number = min(amount for amount in amounts if amount is not None)
        if not minimum:
            chosen_number = max(amount for amount in amounts if amount is not None)
        return _render_number(chosen_number)
    if dates and len(dates) == len(values):
        chosen = min(dates) if minimum else max(dates)
        if all(item.time() == datetime.min.time() for item in dates):
            return chosen.date().isoformat()
        return chosen.strftime(_ISO_DATETIME)
    ordered = min(values) if minimum else max(values)
    return ordered


def _amount(value: str) -> float | None:
    match = _CURRENCY.fullmatch(value.strip())
    if match is not None:
        raw = match.group("amount") or match.group("amount_suffix")
        return float(raw.replace(",", ""))
    if _NUMBER.fullmatch(value):
        return _numeric(value)
    return None


def _numeric(value: str) -> float:
    return float(value.replace(",", ""))


def _render_number(value: float) -> str:
    if value.is_integer():
        return str(int(value))
    return format(value, "f").rstrip("0").rstrip(".")


def _candidates(
    sheets: tuple[DiscoveredSheet, ...] | list[DiscoveredSheet],
    columns: list[list[ColumnProfile]],
) -> list[list[RelationshipCandidate]]:
    universes = [_value_sets(sheet) for sheet in sheets]
    grouped = [[] for _ in sheets]
    for left_index, left_sheet in enumerate(sheets):
        for left_ordinal, left_header in enumerate(left_sheet.headers):
            left_profile = columns[left_index][left_ordinal]
            if left_profile.distinct_ratio is None or left_profile.distinct_ratio >= HIGH_UNIQUENESS:
                continue
            left_values = universes[left_index][left_ordinal]
            if len(left_values) < MIN_OVERLAP:
                continue
            for right_index, right_sheet in enumerate(sheets):
                for right_ordinal, right_header in enumerate(right_sheet.headers):
                    if left_index == right_index and left_ordinal == right_ordinal:
                        continue
                    right_profile = columns[right_index][right_ordinal]
                    if right_profile.distinct_ratio is None or right_profile.distinct_ratio < HIGH_UNIQUENESS:
                        continue
                    right_values = universes[right_index][right_ordinal]
                    if not right_values:
                        continue
                    overlap = left_values & right_values
                    if len(overlap) < MIN_OVERLAP:
                        continue
                    left_coverage = len(overlap) / len(left_values)
                    if left_coverage < MIN_LEFT_COVERAGE:
                        continue
                    grouped[left_index].append(
                        RelationshipCandidate(
                            left_column=left_header,
                            right_column=right_header,
                            right_sheet=right_sheet.name,
                            overlap_count=len(overlap),
                            left_coverage=left_coverage,
                            right_coverage=len(overlap) / len(right_values),
                        )
                    )
    return grouped


def _value_sets(sheet: DiscoveredSheet) -> list[set[str]]:
    sets: list[set[str]] = []
    for ordinal in range(len(sheet.headers)):
        sets.append(
            {
                row[ordinal].strip()
                for row in sheet.rows
                if ordinal < len(row) and row[ordinal].strip()
            }
        )
    return sets
