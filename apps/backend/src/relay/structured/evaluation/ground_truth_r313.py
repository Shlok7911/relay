"""Independent R3.13 ground truth from the original Northstar CSV files.

This module does not import the planner, compiler, discovery, or FX conversion.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

DATA = (
    Path(__file__).resolve().parents[5]
    / "data"
    / "Business_Operations_Intelligence_RAG_Knowledge_Base"
    / "08_Datasets"
)
PEOPLE = (
    Path(__file__).resolve().parents[5]
    / "data"
    / "People_Culture_Workplace_RAG_Knowledge_Base"
    / "People_Culture_Workplace"
    / "11_Datasets"
)


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def _money(value: str) -> Decimal:
    text = (value or "").strip().replace(",", "")
    if not text:
        return Decimal("0")
    return Decimal(text)


def vendor_expense_by_currency() -> dict[tuple[str, str], Decimal]:
    totals: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0"))
    for row in _rows(DATA / "expense_transactions.csv"):
        totals[(row["vendor_id"], row["currency"])] += _money(row["amount"])
    return dict(totals)


def invoice_totals_by_vendor_currency() -> dict[tuple[str, str], Decimal]:
    totals: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0"))
    for row in _rows(DATA / "invoices.csv"):
        totals[(row["vendor_id"], row["currency"])] += _money(row["total_amount"])
    return dict(totals)


def purchase_order_totals_by_vendor_currency() -> dict[tuple[str, str], Decimal]:
    totals: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0"))
    for row in _rows(DATA / "purchase_orders.csv"):
        totals[(row["vendor_id"], row["currency"])] += _money(row["total_amount"])
    return dict(totals)


def employee_counts_by_department() -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for row in _rows(PEOPLE / "employee_directory.csv"):
        counts[row["department"]] += 1
    return dict(counts)


def expense_by_department_currency() -> dict[tuple[str, str], Decimal]:
    totals: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0"))
    for row in _rows(DATA / "expense_transactions.csv"):
        totals[(row["department"], row["currency"])] += _money(row["amount"])
    return dict(totals)


def project_actuals() -> dict[str, Decimal]:
    totals: dict[str, Decimal] = {}
    for row in _rows(DATA / "project_register.csv"):
        totals[row["project_id"]] = _money(row["actual_expenditure"])
    return totals


def expense_by_project_currency() -> dict[tuple[str, str], Decimal]:
    totals: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0"))
    for row in _rows(DATA / "expense_transactions.csv"):
        project = (row.get("project_id") or "").strip()
        if not project:
            continue
        totals[(project, row["currency"])] += _money(row["amount"])
    return dict(totals)


def invoice_counts_by_po() -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for row in _rows(DATA / "invoices.csv"):
        po = (row.get("po_number") or "").strip()
        if po:
            counts[po] += 1
    return dict(counts)


def purchase_orders_without_invoices() -> list[str]:
    invoices = {row["po_number"].strip() for row in _rows(DATA / "invoices.csv") if row.get("po_number", "").strip()}
    missing = []
    for row in _rows(DATA / "purchase_orders.csv"):
        if row["po_number"].strip() not in invoices:
            missing.append(row["po_number"].strip())
    return sorted(set(missing))


def payment_ledger_present() -> bool:
    return False
