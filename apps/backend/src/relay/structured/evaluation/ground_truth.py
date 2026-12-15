"""Independent Northstar totals.

Values are summed from the source CSVs with the csv module and Decimal.
This module does not import the production query pipeline.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

MONEY = Decimal("0.01")

_DATA = (
    Path(__file__).resolve().parents[6]
    / "apps"
    / "data"
    / "Business_Operations_Intelligence_RAG_Knowledge_Base"
    / "08_Datasets"
)


def _rows(name: str) -> list[dict[str, str]]:
    with (_DATA / name).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def quantize_money(value: Decimal) -> Decimal:
    """Round half up to cents. Counts are never passed through this helper."""

    return value.quantize(MONEY, rounding=ROUND_HALF_UP)


def _decimal(value: str) -> Decimal:
    text = (value or "").strip()
    if not text:
        raise ValueError("A source amount is blank.")
    return Decimal(text)


@dataclass(frozen=True)
class SourceFact:
    """One independently calculated amount or count.

    ``currency`` is empty when the source file does not record one.
    ``side`` is ``value`` for a single series and ``left`` or ``right`` for a comparison.
    """

    period: str = ""
    group: str = ""
    currency: str = ""
    amount: Decimal | None = None
    count: int | None = None
    side: str = "value"

    def keyed(self) -> SourceFact:
        amount = quantize_money(self.amount) if self.amount is not None else None
        return SourceFact(
            period=self.period,
            group=self.group.strip(),
            currency=self.currency.strip().upper(),
            amount=amount,
            count=self.count,
            side=self.side,
        )


def _quarter_key(year: str, quarter: str) -> str:
    cleaned = quarter.strip().upper().replace("Q", "")
    return f"{year.strip()}-Q{cleaned}"


def _transaction_quarter(value: str) -> str:
    parsed = date.fromisoformat(value.strip())
    quarter = (parsed.month - 1) // 3 + 1
    return f"{parsed.year}-Q{quarter}"


def operating_expenses_by_quarter() -> dict[str, Decimal]:
    """Reported operating expenses as recorded, keyed by fiscal quarter."""

    totals: dict[str, Decimal] = defaultdict(lambda: Decimal(0))
    for row in _rows("financial_quarterly_summary.csv"):
        key = _quarter_key(row["fiscal_year"], row["fiscal_quarter"])
        totals[key] += _decimal(row["operating_expenses_usd"])
    return dict(totals)


def transaction_totals_by_quarter_currency() -> dict[tuple[str, str], Decimal]:
    """Ledger amounts by transaction_date quarter and source currency. No conversion."""

    totals: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal(0))
    for row in _rows("expense_transactions.csv"):
        key = (_transaction_quarter(row["transaction_date"]), row["currency"].strip().upper())
        totals[key] += _decimal(row["amount"])
    return dict(totals)


def quarterly_allocations() -> dict[tuple[str, str], Decimal]:
    """Department quarterly allocation. Duplicate keys are preserved as a conflict, not summed."""

    found: dict[tuple[str, str], list[Decimal]] = defaultdict(list)
    for row in _rows("department_budgets_quarterly.csv"):
        key = (row["department"].strip(), _quarter_key(row["fiscal_year"], row["fiscal_quarter"]))
        found[key].append(_decimal(row["quarterly_allocation"]))
    if any(len(values) != 1 for values in found.values()):
        raise ValueError("Quarterly allocation has duplicate department periods.")
    return {key: values[0] for key, values in found.items()}


def annual_approved_budgets() -> dict[tuple[str, int], Decimal]:
    """One approved annual budget per department and year. Conflicting repeats are rejected."""

    found: dict[tuple[str, int], set[Decimal]] = defaultdict(set)
    for row in _rows("department_budgets_quarterly.csv"):
        key = (row["department"].strip(), int(row["fiscal_year"]))
        found[key].add(_decimal(row["annual_approved_budget"]))
    conflicts = {key: values for key, values in found.items() if len(values) != 1}
    if conflicts:
        raise ValueError("Annual approved budget is not stable within a department year.")
    return {key: next(iter(values)) for key, values in found.items()}


def budget_currency_recorded() -> bool:
    header = next(csv.reader((_DATA / "department_budgets_quarterly.csv").open(encoding="utf-8")))
    return any(name.strip().lower() in {"currency", "currency_code"} for name in header)


def transaction_totals_by_department_year_currency() -> dict[tuple[str, int, str], Decimal]:
    totals: dict[tuple[str, int, str], Decimal] = defaultdict(lambda: Decimal(0))
    for row in _rows("expense_transactions.csv"):
        parsed = date.fromisoformat(row["transaction_date"].strip())
        key = (row["department"].strip(), parsed.year, row["currency"].strip().upper())
        totals[key] += _decimal(row["amount"])
    return dict(totals)


def _in_year(value: str, year: int | None) -> bool:
    if year is None:
        return True
    parsed = date.fromisoformat(value.strip())
    return parsed.year == year


def _period_for(value: str, grain: str | None) -> str:
    if not grain:
        return ""
    parsed = date.fromisoformat(value.strip())
    if grain == "year":
        return str(parsed.year)
    if grain == "month":
        return f"{parsed.year:04d}-{parsed.month:02d}"
    if grain == "quarter":
        quarter = (parsed.month - 1) // 3 + 1
        return f"{parsed.year}-Q{quarter}"
    raise ValueError(f"Unsupported grain {grain}.")


def _finish(totals: dict[tuple[str, str, str], Decimal]) -> tuple[SourceFact, ...]:
    facts = [
        SourceFact(period=period, group=group, currency=currency, amount=amount).keyed()
        for (period, group, currency), amount in totals.items()
    ]
    return tuple(sorted(facts, key=lambda item: (item.period, item.group, item.currency)))


def transaction_facts(
    *,
    year: int | None = None,
    department: str | None = None,
    currency: str | None = None,
    amount_gt: Decimal | None = None,
    grain: str | None = None,
    by_department: bool = False,
) -> tuple[SourceFact, ...]:
    """Ledger ``amount`` by source currency. Refunds stay negative. No conversion."""

    totals: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal(0))
    for row in _rows("expense_transactions.csv"):
        if not _in_year(row["transaction_date"], year):
            continue
        if department is not None and row["department"].strip() != department:
            continue
        code = row["currency"].strip().upper()
        if currency is not None and code != currency.upper():
            continue
        amount = _decimal(row["amount"])
        if amount_gt is not None and not amount > amount_gt:
            continue
        period = _period_for(row["transaction_date"], grain)
        group = row["department"].strip() if by_department else ""
        totals[(period, group, code)] += amount
    return _finish(totals)


def transaction_row_facts(
    *,
    department: str | None = None,
    currency: str | None = None,
    amount_gt: Decimal | None = None,
    year: int | None = None,
) -> tuple[SourceFact, ...]:
    """One fact per matching ledger row. Used when the question lists records instead of summing them."""

    facts: list[SourceFact] = []
    for row in _rows("expense_transactions.csv"):
        if not _in_year(row["transaction_date"], year):
            continue
        if department is not None and row["department"].strip() != department:
            continue
        code = row["currency"].strip().upper()
        if currency is not None and code != currency.upper():
            continue
        amount = _decimal(row["amount"])
        if amount_gt is not None and not amount > amount_gt:
            continue
        facts.append(SourceFact(currency=code, amount=amount).keyed())
    return tuple(facts)


def operating_facts(*, year: int | None = None, by_quarter: bool = False) -> tuple[SourceFact, ...]:
    """Reported operating expenses. The source column is USD. Quarters are not invented."""

    totals: dict[str, Decimal] = defaultdict(lambda: Decimal(0))
    for row in _rows("financial_quarterly_summary.csv"):
        fiscal_year = int(row["fiscal_year"])
        if year is not None and fiscal_year != year:
            continue
        period = _quarter_key(row["fiscal_year"], row["fiscal_quarter"]) if by_quarter else ""
        totals[period] += _decimal(row["operating_expenses_usd"])
    return tuple(
        SourceFact(period=period, currency="USD", amount=amount).keyed()
        for period, amount in sorted(totals.items())
    )


def invoice_facts(
    *,
    year: int | None = None,
    status: str | None = None,
    grain: str | None = None,
    amount_gt: Decimal | None = None,
    vendor: str | None = None,
) -> tuple[SourceFact, ...]:
    """Invoice ``total_amount`` by recorded currency. A payment date is never used."""

    totals: dict[tuple[str, str, str], Decimal] = defaultdict(lambda: Decimal(0))
    for row in _rows("invoices.csv"):
        if not _in_year(row["invoice_date"], year):
            continue
        if status is not None and row["payment_status"].strip() != status:
            continue
        if vendor is not None and row["vendor_name"].strip() != vendor:
            continue
        amount = _decimal(row["total_amount"])
        if amount_gt is not None and not amount > amount_gt:
            continue
        period = _period_for(row["invoice_date"], grain)
        code = row["currency"].strip().upper()
        totals[(period, "", code)] += amount
    return _finish(totals)


def invoice_row_facts(
    *,
    status: str | None = None,
    currency: str | None = None,
    amount_gt: Decimal | None = None,
) -> tuple[SourceFact, ...]:
    facts: list[SourceFact] = []
    for row in _rows("invoices.csv"):
        if status is not None and row["payment_status"].strip() != status:
            continue
        code = row["currency"].strip().upper()
        if currency is not None and code != currency.upper():
            continue
        amount = _decimal(row["total_amount"])
        if amount_gt is not None and not amount > amount_gt:
            continue
        facts.append(SourceFact(currency=code, amount=amount).keyed())
    return tuple(facts)


def employee_facts(*, department: str | None = None, by_department: bool = False) -> tuple[SourceFact, ...]:
    """Row counts from the employee file. This is not a joining trend and does not require a hire date."""

    counts: dict[str, int] = defaultdict(int)
    for row in _rows("employee_reference.csv"):
        if department is not None and row["department"].strip() != department:
            continue
        group = row["department"].strip() if by_department else ""
        counts[group] += 1
    return tuple(
        SourceFact(group=group, count=count).keyed()
        for group, count in sorted(counts.items())
    )


def project_row_facts() -> tuple[SourceFact, ...]:
    """Project expenditure amounts as recorded. The file has no currency and no expenditure date."""

    facts: list[SourceFact] = []
    for row in _rows("project_register.csv"):
        facts.append(SourceFact(group=row["project_name"].strip(), amount=_decimal(row["actual_expenditure"])).keyed())
    return tuple(facts)


def project_total() -> SourceFact:
    amount = sum((fact.amount or Decimal(0) for fact in project_row_facts()), Decimal(0))
    return SourceFact(amount=amount).keyed()


def quarterly_allocation_facts(*, year: int | None = None) -> tuple[SourceFact, ...]:
    totals: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal(0))
    seen: dict[tuple[str, str], int] = defaultdict(int)
    for row in _rows("department_budgets_quarterly.csv"):
        fiscal_year = int(row["fiscal_year"])
        if year is not None and fiscal_year != year:
            continue
        period = _quarter_key(row["fiscal_year"], row["fiscal_quarter"])
        group = row["department"].strip()
        seen[(period, group)] += 1
        totals[(period, group)] += _decimal(row["quarterly_allocation"])
    if any(count != 1 for count in seen.values()):
        raise ValueError("Quarterly allocation has duplicate department periods.")
    return tuple(
        SourceFact(period=period, group=group, amount=amount).keyed()
        for (period, group), amount in sorted(totals.items())
    )


def annual_budget_facts() -> tuple[SourceFact, ...]:
    """One approved annual budget per department and year. The repeated quarterly copies are not summed."""

    found = annual_approved_budgets()
    return tuple(
        SourceFact(period=str(year), group=department, amount=amount).keyed()
        for (department, year), amount in sorted(found.items(), key=lambda item: (str(item[0][1]), item[0][0]))
    )


def highest_annual_budget() -> tuple[SourceFact, ...]:
    """Department with the greatest approved annual budget across years. Ties stay tied. Currency stays blank."""

    by_department: dict[str, Decimal] = {}
    for (department, _year), amount in annual_approved_budgets().items():
        current = by_department.get(department)
        if current is None or amount > current:
            by_department[department] = amount
    if not by_department:
        return ()
    best = max(by_department.values())
    return tuple(
        SourceFact(group=department, amount=amount).keyed()
        for department, amount in sorted(by_department.items())
        if amount == best
    )


def winning_facts(facts: tuple[SourceFact, ...]) -> tuple[SourceFact, ...]:
    """Groups that hold the maximum amount inside each period and currency. Ties are all returned."""

    buckets: dict[tuple[str, str], list[SourceFact]] = defaultdict(list)
    for fact in facts:
        buckets[(fact.period, fact.currency)].append(fact)
    winners: list[SourceFact] = []
    for bucket in buckets.values():
        best = max(fact.amount or Decimal(0) for fact in bucket)
        winners.extend(fact for fact in bucket if fact.amount == best)
    return tuple(sorted(winners, key=lambda item: (item.period, item.currency, item.group)))


def budget_currency_audit() -> dict[str, object]:
    """Currency is missing on the budget file. Company reporting currency is not applied to it."""

    header = next(csv.reader((_DATA / "department_budgets_quarterly.csv").open(encoding="utf-8")))
    return {
        "source_file": "department_budgets_quarterly.csv",
        "header": header,
        "currency_column_present": budget_currency_recorded(),
        "company_reporting_currency_in_readme": "USD",
        "applied_to_budget_rows": False,
        "decision": "currency_unavailable",
        "reason": (
            "The budget CSV has no currency column. The knowledge-base README states a company "
            "reporting currency and an expense conversion column, amount_in_reporting_currency. "
            "That statement does not identify the currency of department budget figures, so no "
            "budget currency is inferred and no variance against transaction expenditure is calculated."
        ),
    }


def boundary_dates_present() -> dict[str, bool]:
    stamps = {row["transaction_date"].strip() for row in _rows("expense_transactions.csv")}
    return {
        "includes_2025_01_01": "2025-01-01" in stamps,
        "includes_2024_12_31": "2024-12-31" in stamps,
        "includes_2025_12_31": "2025-12-31" in stamps,
        "includes_2026_01_01": "2026-01-01" in stamps,
    }
