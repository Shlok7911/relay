"""Canonical coercion without a database."""

import ast
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from relay.ingestion.transforms import TransformFailure, render_value, transform_value
from relay.registry.types import CanonicalField, FieldType, IdentifierRole

MODULE = Path(__file__).resolve().parents[2] / "src" / "relay" / "ingestion" / "transforms.py"


def _field(data_type: FieldType, **kwargs: object) -> CanonicalField:
    return CanonicalField(name="value", data_type=data_type, **kwargs)  # type: ignore[arg-type]


def test_transform_module_does_not_import_a_database_or_the_api():
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    lowered = [name.lower() for name in imported]
    assert not any("sqlalchemy" in name or "fastapi" in name for name in lowered)


def test_blank_optional_values_are_null():
    for data_type in (
        FieldType.STRING,
        FieldType.DECIMAL,
        FieldType.DATE,
        FieldType.DATETIME,
        FieldType.BOOLEAN,
        FieldType.ENUM,
    ):
        field = _field(data_type, enum_values=("active",) if data_type == FieldType.ENUM else ())
        assert transform_value("  ", field) is None


def test_string_keeps_internal_text_and_rejects_overlong_values():
    field = _field(FieldType.STRING, max_length=4)
    assert transform_value("  Ab ", field) == "Ab"
    with pytest.raises(TransformFailure) as caught:
        transform_value("abcde", field)
    assert caught.value.code == "value_too_long"


def test_decimal_parsing_rejects_exponents_and_extra_scale():
    field = _field(FieldType.DECIMAL)
    assert transform_value("513.4", field) == Decimal("513.4")
    assert transform_value("1,185.02", field) == Decimal("1185.02")
    assert transform_value("$1,185.02", field) == Decimal("1185.02")
    assert transform_value("USD 10", field) == Decimal("10")
    for raw in ("1e2", "1.23456", "nope", "NaN"):
        with pytest.raises(TransformFailure) as caught:
            transform_value(raw, field)
        assert caught.value.code == "invalid_decimal"


def test_dates_accept_one_format_and_reject_ambiguous_slashes():
    field = _field(FieldType.DATE)
    assert transform_value("2026-10-14", field) == date(2026, 10, 14)
    assert transform_value("2026-10-14", field, "date:%Y-%m-%d") == date(2026, 10, 14)
    assert transform_value("13/01/2026", field) == date(2026, 1, 13)
    with pytest.raises(TransformFailure) as ambiguous:
        transform_value("01/02/2026", field)
    assert ambiguous.value.code == "invalid_date"
    with pytest.raises(TransformFailure) as narrowed:
        transform_value("14/10/2026", field, "date:%Y-%m-%d")
    assert narrowed.value.code == "invalid_date"


def test_datetime_does_not_invent_midnight_or_a_timezone():
    field = _field(FieldType.DATETIME)
    parsed = transform_value("2026-10-14T09:30:00", field)
    assert parsed == datetime(2026, 10, 14, 9, 30, 0)
    assert transform_value("2026-10-14 09:30:00", field) == datetime(2026, 10, 14, 9, 30, 0)
    with pytest.raises(TransformFailure) as date_only:
        transform_value("2026-10-14", field)
    assert date_only.value.code == "invalid_datetime"
    with pytest.raises(TransformFailure) as zoned:
        transform_value("2026-10-14T09:30:00Z", field)
    assert zoned.value.code == "invalid_datetime"


def test_booleans_use_the_resolver_tokens():
    field = _field(FieldType.BOOLEAN)
    assert transform_value(" YES ", field) is True
    assert transform_value("no", field) is False
    assert transform_value("1", field) is True
    assert transform_value("0", field) is False
    with pytest.raises(TransformFailure) as caught:
        transform_value("maybe", field)
    assert caught.value.code == "invalid_boolean"


def test_enums_casefold_to_the_registry_spelling():
    field = _field(FieldType.ENUM, enum_values=("active", "on_leave", "terminated"))
    assert transform_value(" Active ", field) == "active"
    with pytest.raises(TransformFailure) as folded:
        transform_value("on leave", field)
    assert folded.value.code == "invalid_enum"
    with pytest.raises(TransformFailure) as unknown:
        transform_value("retired", field)
    assert unknown.value.code == "invalid_enum"
    level = _field(FieldType.ENUM, enum_values=tuple(f"L{item}" for item in range(1, 11)))
    assert transform_value("L10", level) == "L10"


def test_render_value_does_not_add_scale_or_a_timezone():
    assert render_value(Decimal("513.4")) == "513.4"
    assert render_value(date(2026, 10, 14)) == "2026-10-14"
    assert render_value(datetime(2026, 10, 14, 9, 30, 0)) == "2026-10-14T09:30:00"
    assert render_value(True) is True
    assert render_value(None) is None
