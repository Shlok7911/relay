"""Independent R3.14 totals from the original Northstar CSV files.

This module uses the csv module and Decimal. It does not import the query
planner, relationship resolver, SQL compiler, executor, or FX conversion.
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


def _totals(path: Path, key_name: str, amount_name: str) -> dict[tuple[str, str], Decimal]:
    totals: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0"))
    for row in _rows(path):
        totals[((row.get(key_name) or "").strip(), (row.get("currency") or "").strip())] += _money(row.get(amount_name) or "")
    return dict(totals)


def purchase_order_totals_by_vendor() -> dict[tuple[str, str], Decimal]:
    return _totals(DATA / "purchase_orders.csv", "vendor_id", "total_amount")


def invoice_totals_by_vendor() -> dict[tuple[str, str], Decimal]:
    return _totals(DATA / "invoices.csv", "vendor_id", "total_amount")


def purchase_order_totals_by_project() -> dict[tuple[str, str], Decimal]:
    return _totals(DATA / "purchase_orders.csv", "project_id", "total_amount")


def vendor_names() -> dict[str, str]:
    names = {}
    for row in _rows(DATA / "vendor_master.csv"):
        names[(row.get("vendor_id") or "").strip()] = (row.get("legal_name") or "").strip()
    for row in _rows(DATA / "purchase_orders.csv"):
        names.setdefault((row.get("vendor_id") or "").strip(), (row.get("vendor_name") or "").strip())
    for row in _rows(DATA / "invoices.csv"):
        names.setdefault((row.get("vendor_id") or "").strip(), (row.get("vendor_name") or "").strip())
    return names


def project_names() -> dict[str, str]:
    return {
        (row.get("project_id") or "").strip(): (row.get("project_name") or "").strip()
        for row in _rows(DATA / "project_register.csv")
    }


def employee_counts_by_department() -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for row in _rows(PEOPLE / "employee_directory.csv"):
        counts[(row.get("department") or "").strip()] += 1
    return dict(counts)


def project_counts_by_department() -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for row in _rows(DATA / "project_register.csv"):
        counts[(row.get("department") or "").strip()] += 1
    return dict(counts)


def currencies_in_purchase_orders() -> set[str]:
    return {(row.get("currency") or "").strip() for row in _rows(DATA / "purchase_orders.csv")}
