"""Read CSV and XLSX files without dropping sheets, rows, or cell text.

Formulas are kept as formula text. They are not evaluated and not replaced
with blanks. Empty sheets are returned so the caller can report them.
"""

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime, time
from io import BytesIO
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.cell.cell import Cell
from openpyxl.utils.exceptions import InvalidFileException

from relay.structured.errors import StructuredError
from relay.structured.files import MAX_COLUMNS, MAX_DATA_ROWS


@dataclass(frozen=True)
class ParsedSheet:
    name: str
    rows: tuple[tuple[str, ...], ...]
    formula_positions: frozenset[tuple[int, int]]


def parse_upload(suffix: str, data: bytes, sheet_name: str) -> tuple[ParsedSheet, ...]:
    if suffix == ".csv":
        return (parse_csv_bytes(data, sheet_name),)
    if suffix == ".xlsx":
        return parse_xlsx_bytes(data)
    raise StructuredError("unsupported_type", "Only .csv and .xlsx files are accepted.", status_code=400)


def parse_csv_bytes(data: bytes, name: str) -> ParsedSheet:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise StructuredError("malformed_file", "The CSV file is not valid UTF-8.") from exc
    if "\x00" in text:
        raise StructuredError("malformed_file", "The CSV file contains binary data.")
    delimiter = _detect_delimiter(text)
    try:
        parsed = tuple(tuple(row) for row in csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as exc:
        raise StructuredError("malformed_file", "The CSV file could not be parsed.") from exc
    _guard_size(parsed)
    return ParsedSheet(name=name or "data", rows=parsed, formula_positions=frozenset())


def parse_xlsx_bytes(data: bytes) -> tuple[ParsedSheet, ...]:
    try:
        workbook = load_workbook(BytesIO(data), data_only=False, keep_links=False)
    except (BadZipFile, InvalidFileException, OSError, ValueError) as exc:
        raise StructuredError("malformed_file", "The Excel file could not be opened.") from exc
    try:
        if workbook.vba_archive is not None:
            raise StructuredError(
                "macro_rejected",
                "Macro and legacy Excel workbooks are not accepted.",
                status_code=400,
            )
        sheets = tuple(_read_sheet(workbook, worksheet.title) for worksheet in workbook.worksheets)
    finally:
        workbook.close()
    return sheets


def _read_sheet(workbook, title: str) -> ParsedSheet:
    worksheet = workbook[title]
    max_row = worksheet.max_row or 0
    max_column = worksheet.max_column or 0
    if max_row > MAX_DATA_ROWS + 1 or max_column > MAX_COLUMNS:
        raise StructuredError(
            "too_many_rows" if max_row > MAX_DATA_ROWS + 1 else "too_many_columns",
            _size_message(max_row - 1 if max_row else 0, max_column),
        )
    rows: list[tuple[str, ...]] = []
    formulas: set[tuple[int, int]] = set()
    if max_row and max_column:
        for row_index, row in enumerate(worksheet.iter_rows(min_row=1, max_row=max_row, max_col=max_column)):
            texts: list[str] = []
            for column_index, cell in enumerate(row):
                text, is_formula = _cell_text(cell)
                texts.append(text)
                if is_formula:
                    formulas.add((row_index, column_index))
            rows.append(tuple(texts))
    _guard_size(tuple(rows))
    return ParsedSheet(name=title or "Sheet", rows=tuple(rows), formula_positions=frozenset(formulas))


def _cell_text(cell: Cell) -> tuple[str, bool]:
    value = cell.value
    if cell.data_type == "f" or (isinstance(value, str) and value.startswith("=")):
        return "" if value is None else str(value), True
    if value is None:
        return "", False
    if isinstance(value, bool):
        return "true" if value else "false", False
    if isinstance(value, datetime):
        if value.time() == time.min:
            return value.date().isoformat(), False
        return value.strftime("%Y-%m-%dT%H:%M:%S"), False
    if isinstance(value, date):
        return value.isoformat(), False
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value), False
    if isinstance(value, float):
        rendered = str(int(value)) if value.is_integer() else format(value, "f").rstrip("0").rstrip(".")
        return rendered or "0", False
    return str(value), False


def _detect_delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:8])
    if not sample.strip():
        return ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        return ","
    if dialect.delimiter in {",", ";", "\t"}:
        return dialect.delimiter
    return ","


def _guard_size(rows: tuple[tuple[str, ...], ...]) -> None:
    width = max((len(row) for row in rows), default=0)
    data_rows = max(len(rows) - 1, 0)
    if data_rows > MAX_DATA_ROWS or width > MAX_COLUMNS:
        raise StructuredError(
            "too_many_rows" if data_rows > MAX_DATA_ROWS else "too_many_columns",
            _size_message(data_rows, width),
        )


def _size_message(data_rows: int, width: int) -> str:
    if data_rows > MAX_DATA_ROWS:
        return f"This file has {data_rows} data rows. Relay stores at most {MAX_DATA_ROWS} and did not keep this file."
    return f"This file has {width} columns. Relay stores at most {MAX_COLUMNS} and did not keep this file."
