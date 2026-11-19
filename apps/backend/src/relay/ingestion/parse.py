"""Read CSV and XLSX files into text tables.

Excel formulas are recorded and replaced with blanks. They are never
evaluated. CSV text is kept as data, including cells that begin with ``=``.
"""

import csv
from datetime import date, datetime, time
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.cell.cell import Cell
from openpyxl.workbook.workbook import Workbook

from relay.schemas.dataset import FormulaBlank, RawTable

_DELIMITERS = (",", ";", "\t")
_CURRENCY_MARKS = ("$", "€", "£")


def parse_path(path: Path) -> tuple[RawTable, ...]:
    suffix = path.suffix.lower()
    data = path.read_bytes()
    if suffix == ".csv":
        return (parse_csv_bytes(data, path.stem or "data"),)
    if suffix == ".xlsx":
        return parse_xlsx_bytes(data)
    if suffix in {".xlsm", ".xls"}:
        raise ValueError(f"{suffix} files are not accepted")
    raise ValueError(f"unsupported file type {suffix or '(none)'}")


def parse_csv_bytes(data: bytes, name: str) -> RawTable:
    text = data.decode("utf-8-sig")
    delimiter = _detect_delimiter(text)
    rows: list[tuple[str, ...]] = []
    for raw_line in text.splitlines():
        if not raw_line.strip():
            rows.append(())
            continue
        rows.append(tuple(cell.strip() for cell in _split_delimited(raw_line, delimiter)))
    return RawTable(name=name, rows=tuple(rows))


def parse_xlsx_bytes(data: bytes) -> tuple[RawTable, ...]:
    workbook = load_workbook(BytesIO(data), data_only=False, keep_links=False)
    try:
        if workbook.vba_archive is not None:
            raise ValueError("macro workbooks are not accepted")
        tables = tuple(_read_sheet(workbook, sheet.title) for sheet in workbook.worksheets)
    finally:
        workbook.close()
    return tuple(table for table in tables if _table_has_content(table))


def _read_sheet(workbook: Workbook, title: str) -> RawTable:
    worksheet = workbook[title]
    rows: list[tuple[str, ...]] = []
    blanks: list[FormulaBlank] = []
    for row_number, row in enumerate(worksheet.iter_rows(), start=1):
        texts: list[str] = []
        for column_number, cell in enumerate(row, start=1):
            text, is_formula = _cell_text(cell)
            texts.append(text)
            if is_formula:
                blanks.append(FormulaBlank(row=row_number, column=column_number))
        rows.append(tuple(texts))
    return RawTable(name=title, rows=tuple(rows), formula_blanks=tuple(blanks))


def _cell_text(cell: Cell) -> tuple[str, bool]:
    value = cell.value
    if cell.data_type == "f" or (isinstance(value, str) and value.startswith("=")):
        return "", True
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
        return _with_currency_mark(str(value), cell.number_format), False
    if isinstance(value, float):
        rendered = str(int(value)) if value.is_integer() else _trim_float(value)
        return _with_currency_mark(rendered, cell.number_format), False
    text = str(value).strip()
    if text.startswith("="):
        return "", True
    return text, False


def _with_currency_mark(rendered: str, number_format: str | None) -> str:
    if not number_format:
        return rendered
    for mark in _CURRENCY_MARKS:
        if mark in number_format:
            return f"{mark}{rendered}"
    return rendered


def _trim_float(value: float) -> str:
    rendered = format(value, "f").rstrip("0").rstrip(".")
    return rendered or "0"


def _table_has_content(table: RawTable) -> bool:
    return any(any(cell.strip() for cell in row) for row in table.rows)


def _detect_delimiter(text: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()][:8]
    best = ","
    best_count = -1
    for delimiter in _DELIMITERS:
        counts = [count for line in lines if (count := _split_count(line, delimiter)) > 0]
        if not counts or len(set(counts)) != 1:
            continue
        if counts[0] > best_count:
            best = delimiter
            best_count = counts[0]
    return best


def _split_count(line: str, delimiter: str) -> int:
    return len(_split_delimited(line, delimiter)) - 1


def _split_delimited(line: str, delimiter: str) -> list[str]:
    return next(csv.reader([line], delimiter=delimiter))
