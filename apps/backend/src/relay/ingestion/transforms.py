"""Deterministic canonical value coercion.

One source string becomes one canonical value, or a typed error. Blank input
becomes null. Nothing here invents a timezone, rounds a decimal, or guesses
an ambiguous date.
"""

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation

from relay.registry.types import CanonicalField, FieldType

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
_TRUE = frozenset({"true", "yes", "1"})
_FALSE = frozenset({"false", "no", "0"})
_MONTH_FORMATS = ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y")
_DATETIME_FORMATS = ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S")
_MAX_DECIMAL_PLACES = 4


class TransformFailure(Exception):
    """A source value that cannot become the canonical type."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def transform_value(
    raw: str,
    field: CanonicalField,
    transform_spec: str | None = None,
) -> object | None:
    """Return a canonical value, or None when the stripped input is blank.

    References are not coerced here. The preview uses stored relationship links
    for those fields.
    """

    text = raw.strip()
    if text == "":
        return None
    if field.data_type == FieldType.STRING:
        return _string(text, field)
    if field.data_type == FieldType.DECIMAL:
        return _decimal(text)
    if field.data_type == FieldType.DATE:
        return _date(text, _spec_format(transform_spec, "date"))
    if field.data_type == FieldType.DATETIME:
        return _datetime(text, _spec_format(transform_spec, "datetime"))
    if field.data_type == FieldType.BOOLEAN:
        return _boolean(text)
    if field.data_type == FieldType.ENUM:
        return _enum(text, field)
    raise TransformFailure(
        "invalid_value",
        f"Field {field.name} has no value transform.",
    )


def render_value(value: object | None) -> object | None:
    """Render a canonical value as JSON-ready data without changing it."""

    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, Decimal):
        rendered = format(value, "f")
        if "." in rendered:
            rendered = rendered.rstrip("0").rstrip(".")
        return rendered
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%S")
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _spec_format(transform_spec: str | None, prefix: str) -> str | None:
    if transform_spec is None:
        return None
    head, separator, fmt = transform_spec.partition(":")
    if separator != ":" or head != prefix or fmt == "":
        return None
    return fmt


def _string(text: str, field: CanonicalField) -> str:
    if field.max_length is not None and len(text) > field.max_length:
        raise TransformFailure(
            "value_too_long",
            f"{field.name} is longer than {field.max_length} characters.",
        )
    return text


def _decimal(text: str) -> Decimal:
    amount = _amount(text)
    if amount is None or "e" in amount.lower():
        raise TransformFailure("invalid_decimal", f"{text!r} is not a decimal.")
    try:
        value = Decimal(amount)
    except InvalidOperation as exc:
        raise TransformFailure("invalid_decimal", f"{text!r} is not a decimal.") from exc
    if not value.is_finite():
        raise TransformFailure("invalid_decimal", f"{text!r} is not a decimal.")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -_MAX_DECIMAL_PLACES:
        raise TransformFailure(
            "invalid_decimal",
            f"{text!r} has more than {_MAX_DECIMAL_PLACES} decimal places.",
        )
    return value


def _amount(text: str) -> str | None:
    currency = _CURRENCY.fullmatch(text)
    if currency is not None:
        amount = currency.group("amount") or currency.group("amount_suffix")
        return amount.replace(",", "")
    if _NUMBER.fullmatch(text) is None:
        return None
    return text.replace(",", "")


def _date(text: str, forced: str | None):
    if forced is not None:
        parsed = _parse(text, forced)
        if parsed is None:
            raise TransformFailure("invalid_date", f"{text!r} is not a date.")
        return parsed.date()
    formats = _date_formats(text)
    if len(formats) != 1:
        raise TransformFailure("invalid_date", f"{text!r} is not a date.")
    parsed = _parse(text, formats[0])
    if parsed is None:
        raise TransformFailure("invalid_date", f"{text!r} is not a date.")
    return parsed.date()


def _datetime(text: str, forced: str | None) -> datetime:
    if forced is not None:
        parsed = _parse(text, forced)
        if parsed is None:
            raise TransformFailure("invalid_datetime", f"{text!r} is not a datetime.")
        return parsed.replace(tzinfo=None)
    matches = [fmt for fmt in _DATETIME_FORMATS if _parse(text, fmt) is not None]
    if len(matches) != 1:
        raise TransformFailure("invalid_datetime", f"{text!r} is not a datetime.")
    parsed = _parse(text, matches[0])
    if parsed is None:
        raise TransformFailure("invalid_datetime", f"{text!r} is not a datetime.")
    return parsed


def _boolean(text: str) -> bool:
    token = text.casefold()
    if token in _TRUE:
        return True
    if token in _FALSE:
        return False
    raise TransformFailure("invalid_boolean", f"{text!r} is not a boolean.")


def _enum(text: str, field: CanonicalField) -> str:
    folded = text.casefold()
    matches = [value for value in field.enum_values if value.casefold() == folded]
    if len(matches) != 1:
        raise TransformFailure(
            "invalid_enum",
            f"{text!r} is not one of {', '.join(field.enum_values)}.",
        )
    return matches[0]


def _date_formats(value: str) -> list[str]:
    if _parse(value, "%Y-%m-%d") is not None:
        return ["%Y-%m-%d"]
    slash = _slash_formats(value)
    if slash:
        return slash
    return [fmt for fmt in _MONTH_FORMATS if _parse(value, fmt) is not None]


def _slash_formats(value: str) -> list[str]:
    match = _SLASH_DATE.fullmatch(value)
    if match is None:
        return []
    first = int(match.group("first"))
    second = int(match.group("second"))
    day_first = _parse(value, "%d/%m/%Y") is not None
    month_first = _parse(value, "%m/%d/%Y") is not None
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


def _parse(value: str, date_format: str) -> datetime | None:
    try:
        return datetime.strptime(value, date_format)
    except ValueError:
        return None
