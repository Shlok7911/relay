"""Controlled SQLAlchemy expressions for safe extraction & casting from JSONB arrays.

Source values stored in ``structured_records.source_values`` are never mutated.
All casts guard against invalid text, formula strings, invalid calendar dates,
and ambiguous currency symbols so PostgreSQL neither crashes nor silently
coerces bad data into zero or invented currencies.
"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    ColumnElement,
    Integer,
    Numeric,
    Text,
    and_,
    case,
    cast,
    func,
    literal,
    null,
    or_,
)
from sqlalchemy.dialects.postgresql import ARRAY

from relay.structured.query.plan import DateOrder, TimeGrain
from relay.structured.validate import CURRENCY_CODES

# ISO 4217 codes recognised directly from currency columns.
RECOGNISED_CURRENCY_CODES: tuple[str, ...] = tuple(
    sorted(
        CURRENCY_CODES
        | {
            "CNY",
            "NZD",
            "HKD",
            "MXN",
            "SEK",
            "NOK",
            "DKK",
            "ZAR",
            "TRY",
            "BRL",
            "KRW",
            "MYR",
            "PHP",
            "IDR",
            "THB",
            "PLN",
            "CZK",
            "ILS",
            "EGP",
            "PKR",
            "BDT",
        }
    )
)

# Symbols that correspond to multiple ISO currencies and therefore MUST NOT be
# silently mapped to a single currency (e.g. "$" could be USD, CAD, AUD, SGD).
DOLLAR_COMPATIBLE_CODES: tuple[str, ...] = ("USD", "CAD", "AUD", "SGD", "NZD", "HKD", "MXN")
YEN_COMPATIBLE_CODES: tuple[str, ...] = ("JPY", "CNY")

_DECIMAL_REGEX = r"^-?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)$"
_INTEGER_REGEX = r"^-?[0-9]+$"
_ISO_DATE_REGEX = r"^([0-9]{4})[-/]([0-9]{2})[-/]([0-9]{2})(?:$|[T ][0-9]{2}:[0-9]{2}:[0-9]{2})"
_SLASH_DATE_REGEX = r"^([0-9]{1,2})[/-]([0-9]{1,2})[/-]([0-9]{4})$"
_NAMED_DMY_REGEX = r"^([0-9]{1,2})[\s-](jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s-]([0-9]{4})$"
_NAMED_MDY_REGEX = r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+([0-9]{1,2}),?\s+([0-9]{4})$"


def raw_cell(record_alias, ordinal: int) -> ColumnElement[str]:
    """Extract raw cell text at ``ordinal`` from JSONB array (NULL-safe)."""

    return record_alias.c.source_values[literal(ordinal)].astext


def trimmed_cell(raw: ColumnElement[str]) -> ColumnElement[str]:
    return func.btrim(raw)


def is_blank(raw: ColumnElement[str]) -> ColumnElement[bool]:
    return or_(raw.is_(None), func.btrim(raw) == "")


def is_formula(raw: ColumnElement[str]) -> ColumnElement[bool]:
    return and_(raw.is_not(None), func.left(func.btrim(raw), 1) == "=")


def _cleaned_numeric_text(raw: ColumnElement[str]) -> ColumnElement[str]:
    t = func.btrim(raw)
    is_paren_neg = and_(
        func.left(t, 1) == "(",
        func.right(t, 1) == ")",
        func.length(t) > 2,
    )
    unwrapped = case(
        (is_paren_neg, func.btrim(func.substr(t, 2, func.length(t) - 2))),
        else_=t,
    )
    # Strip whitespace, commas, and known currency symbols for numeric parsing.
    # Currency symbol presence is audited separately by embedded_currency_symbol().
    stripped = func.regexp_replace(unwrapped, literal(r"[\s,$€£₹¥]"), literal(""), literal("g"))
    without_pct = case(
        (
            and_(
                func.right(stripped, 1) == "%",
                func.strpos(func.left(stripped, func.length(stripped) - 1), "%") == 0,
            ),
            func.left(stripped, func.length(stripped) - 1),
        ),
        else_=stripped,
    )
    return case(
        (
            is_paren_neg,
            case(
                (func.left(without_pct, 1) == "-", func.substr(without_pct, 2)),
                else_=func.concat(literal("-"), without_pct),
            ),
        ),
        else_=without_pct,
    )


def safe_numeric(raw: ColumnElement[str]) -> ColumnElement:
    """Cast raw cell text to NUMERIC, returning NULL for blanks, formulas, and invalid text."""

    cleaned = _cleaned_numeric_text(raw)
    valid = and_(
        ~is_blank(raw),
        ~is_formula(raw),
        cleaned.op("~")(literal(_DECIMAL_REGEX)),
    )
    return case((valid, cast(cleaned, Numeric)), else_=null())


def safe_integer(raw: ColumnElement[str]) -> ColumnElement:
    """Cast raw cell text to BIGINT, returning NULL for blanks, formulas, and non-integers."""

    cleaned = _cleaned_numeric_text(raw)
    valid = and_(
        ~is_blank(raw),
        ~is_formula(raw),
        cleaned.op("~")(literal(_INTEGER_REGEX)),
    )
    return case((valid, cast(cleaned, BigInteger)), else_=null())


def safe_boolean(raw: ColumnElement[str]) -> ColumnElement:
    lowered = func.lower(func.btrim(raw))
    return case(
        (and_(~is_formula(raw), lowered.in_(("true", "yes", "1"))), literal(True, type_=Boolean)),
        (and_(~is_formula(raw), lowered.in_(("false", "no", "0"))), literal(False, type_=Boolean)),
        else_=null(),
    )


def embedded_currency_symbol(raw: ColumnElement[str]) -> ColumnElement[str]:
    """Detect embedded currency symbols in an amount cell.

    Ambiguous symbols (``$``, ``¥``) are returned verbatim rather than mapped to
    an assumed currency. Unambiguous symbols map to their ISO codes.
    """

    t = func.coalesce(raw, literal(""))
    return case(
        (func.strpos(t, "$") > 0, literal("$")),
        (func.strpos(t, "¥") > 0, literal("¥")),
        (func.strpos(t, "€") > 0, literal("EUR")),
        (func.strpos(t, "£") > 0, literal("GBP")),
        (func.strpos(t, "₹") > 0, literal("INR")),
        else_=null(),
    )


def normalized_currency_code(raw: ColumnElement[str]) -> ColumnElement[str]:
    """Normalize explicit currency column values without guessing ambiguous symbols.

    Returns an ISO code for recognised 3-letter codes and unambiguous symbols
    (``€``, ``£``, ``₹``). Returns NULL for blanks, ambiguous symbols like ``$``,
    and unrecognised text.
    """

    trimmed = func.btrim(raw)
    upper = func.upper(trimmed)
    return case(
        (is_blank(raw), null()),
        (is_formula(raw), null()),
        (upper.in_(RECOGNISED_CURRENCY_CODES), upper),
        (trimmed == "€", literal("EUR")),
        (trimmed == "£", literal("GBP")),
        (trimmed == "₹", literal("INR")),
        else_=null(),
    )


def is_ambiguous_currency_cell(raw: ColumnElement[str]) -> ColumnElement[bool]:
    trimmed = func.btrim(raw)
    return and_(~is_blank(raw), trimmed.in_(("$", "¥")))


def currency_symbol_conflicts_with_code(
    symbol_expr: ColumnElement[str],
    code_expr: ColumnElement[str],
) -> ColumnElement[bool]:
    """True when an embedded amount symbol contradicts an explicit currency code."""

    return and_(
        symbol_expr.is_not(None),
        code_expr.is_not(None),
        or_(
            and_(symbol_expr == "$", ~code_expr.in_(DOLLAR_COMPATIBLE_CODES)),
            and_(symbol_expr == "¥", ~code_expr.in_(YEN_COMPATIBLE_CODES)),
            and_(~symbol_expr.in_(("$", "¥")), symbol_expr != code_expr),
        ),
    )


def _calendar_valid_date(
    year: ColumnElement[int],
    month: ColumnElement[int],
    day: ColumnElement[int],
) -> ColumnElement:
    leap = or_(
        and_((year % 4) == 0, (year % 100) != 0),
        (year % 400) == 0,
    )
    max_day = case(
        (month.in_((1, 3, 5, 7, 8, 10, 12)), literal(31)),
        (month.in_((4, 6, 9, 11)), literal(30)),
        (and_(month == 2, leap), literal(29)),
        else_=literal(28),
    )
    valid = and_(
        year.between(1000, 9999),
        month.between(1, 12),
        day >= 1,
        day <= max_day,
    )
    return case((valid, func.make_date(year, month, day)), else_=null())


def _month_number(abbrev_lower: ColumnElement[str]) -> ColumnElement[int]:
    return case(
        (abbrev_lower == "jan", literal(1)),
        (abbrev_lower == "feb", literal(2)),
        (abbrev_lower == "mar", literal(3)),
        (abbrev_lower == "apr", literal(4)),
        (abbrev_lower == "may", literal(5)),
        (abbrev_lower == "jun", literal(6)),
        (abbrev_lower == "jul", literal(7)),
        (abbrev_lower == "aug", literal(8)),
        (abbrev_lower == "sep", literal(9)),
        (abbrev_lower == "oct", literal(10)),
        (abbrev_lower == "nov", literal(11)),
        (abbrev_lower == "dec", literal(12)),
        else_=literal(0),
    )


def safe_date(raw: ColumnElement[str], *, date_order: DateOrder | None = None) -> ColumnElement:
    """Safely parse raw cell text into a PostgreSQL DATE without runtime exceptions.

    Supports ISO dates/timestamps, unambiguous slash dates, named-month dates,
    and explicitly disambiguated slash dates when ``date_order`` is provided.
    Ambiguous slash dates (both first and second <= 12) return NULL when
    ``date_order`` is None so they are never silently guessed.
    """

    t = func.btrim(raw)
    lowered = func.lower(t)
    not_formula = and_(~is_blank(raw), ~is_formula(raw))

    # 1. ISO YYYY-MM-DD / YYYY/MM/DD (with optional HH:MM:SS)
    iso_match = and_(not_formula, t.op("~")(literal(_ISO_DATE_REGEX)))
    iso_parts = func.regexp_match(t, literal(_ISO_DATE_REGEX), type_=ARRAY(Text))
    iso_date = _calendar_valid_date(
        cast(iso_parts[1], Integer),
        cast(iso_parts[2], Integer),
        cast(iso_parts[3], Integer),
    )

    # 2. Named DMY: "15 Jan 2026" / "15-Jan-2026"
    named_dmy_match = and_(not_formula, lowered.op("~")(literal(_NAMED_DMY_REGEX)))
    named_dmy_parts = func.regexp_match(lowered, literal(_NAMED_DMY_REGEX), type_=ARRAY(Text))
    named_dmy_date = _calendar_valid_date(
        cast(named_dmy_parts[3], Integer),
        _month_number(named_dmy_parts[2]),
        cast(named_dmy_parts[1], Integer),
    )

    # 3. Named MDY: "Jan 15, 2026"
    named_mdy_match = and_(not_formula, lowered.op("~")(literal(_NAMED_MDY_REGEX)))
    named_mdy_parts = func.regexp_match(lowered, literal(_NAMED_MDY_REGEX), type_=ARRAY(Text))
    named_mdy_date = _calendar_valid_date(
        cast(named_mdy_parts[3], Integer),
        _month_number(named_mdy_parts[1]),
        cast(named_mdy_parts[2], Integer),
    )

    # 4. Slash/dash dates: a/b/YYYY
    slash_match = and_(not_formula, t.op("~")(literal(_SLASH_DATE_REGEX)))
    slash_parts = func.regexp_match(t, literal(_SLASH_DATE_REGEX), type_=ARRAY(Text))
    first = cast(slash_parts[1], Integer)
    second = cast(slash_parts[2], Integer)
    year = cast(slash_parts[3], Integer)

    if date_order == "dmy":
        slash_date = _calendar_valid_date(year, second, first)
    elif date_order == "mdy":
        slash_date = _calendar_valid_date(year, first, second)
    else:
        # Unambiguous slash values only (when one side > 12).
        slash_date = case(
            (and_(first > 12, second <= 12), _calendar_valid_date(year, second, first)),
            (and_(second > 12, first <= 12), _calendar_valid_date(year, first, second)),
            else_=null(),
        )

    return case(
        (iso_match, iso_date),
        (named_dmy_match, named_dmy_date),
        (named_mdy_match, named_mdy_date),
        (slash_match, slash_date),
        else_=null(),
    )


def slash_date_classification(raw: ColumnElement[str]) -> tuple[ColumnElement[bool], ColumnElement[bool], ColumnElement[bool]]:
    """Return boolean expressions ``(is_ambiguous, forces_mdy, forces_dmy)`` for slash dates."""

    t = func.btrim(raw)
    slash_match = and_(~is_blank(raw), ~is_formula(raw), t.op("~")(literal(_SLASH_DATE_REGEX)))
    parts = func.regexp_match(t, literal(_SLASH_DATE_REGEX), type_=ARRAY(Text))
    first = cast(parts[1], Integer)
    second = cast(parts[2], Integer)
    is_ambiguous = and_(slash_match, first.between(1, 12), second.between(1, 12))
    forces_mdy = and_(slash_match, first.between(1, 12), second.between(13, 31))
    forces_dmy = and_(slash_match, first.between(13, 31), second.between(1, 12))
    return is_ambiguous, forces_mdy, forces_dmy


def time_bucket(date_expr: ColumnElement, grain: TimeGrain) -> ColumnElement[str]:
    if grain == "day":
        return func.to_char(date_expr, literal("YYYY-MM-DD"))
    if grain == "month":
        return func.to_char(date_expr, literal("YYYY-MM"))
    if grain == "year":
        return func.to_char(date_expr, literal("YYYY"))
    # quarter -> "YYYY-Q#"
    return case(
        (
            date_expr.is_not(None),
            func.concat(
                cast(cast(func.extract("year", date_expr), Integer), Text),
                literal("-Q"),
                cast(cast(func.extract("quarter", date_expr), Integer), Text),
            ),
        ),
        else_=null(),
    )


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
