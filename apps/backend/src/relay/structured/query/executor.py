"""Dedicated read-only PostgreSQL query executor for validated structured plans.

Every statement executes inside a fresh transaction marked ``READ ONLY`` at the
PostgreSQL server level with a bounded ``statement_timeout``. Only SQLAlchemy
Core ``Select`` objects compiled by ``compiler.py`` may be executed.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import time
from typing import Any
from uuid import UUID

from sqlalchemy import Select, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session

from relay.structured.query.compiler import compile_plan
from relay.structured.query.validate import ValidatedPlan

DEFAULT_STATEMENT_TIMEOUT_MS = 5000


class QueryExecutionError(Exception):
    """Raised when execution fails, times out, or hits a data-integrity guard."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        clarification: bool = False,
        options: tuple[str, ...] = (),
        status_code: int = 400,
    ) -> None:
        self.code = code
        self.message = message
        self.clarification = clarification
        self.options = options
        self.status_code = status_code
        super().__init__(message)


@dataclass(frozen=True)
class ExclusionCounts:
    invalid_numeric: int = 0
    invalid_date: int = 0
    invalid_boolean: int = 0
    formula_cells: int = 0
    null_or_empty: int = 0
    missing_currency: int = 0
    ambiguous_currency: int = 0
    invalid_currency: int = 0
    conflicting_currency: int = 0

    @property
    def total_invalid(self) -> int:
        return (
            self.invalid_numeric
            + self.invalid_date
            + self.invalid_boolean
            + self.formula_cells
            + self.missing_currency
            + self.ambiguous_currency
            + self.invalid_currency
            + self.conflicting_currency
        )


@dataclass(frozen=True)
class ExecutionResult:
    rows: tuple[dict[str, Any], ...]
    matched_record_count: int
    total_row_count: int
    truncated: bool
    duration_ms: float
    statement_timeout_ms: int
    exclusions: ExclusionCounts
    warnings: tuple[str, ...]
    currencies_observed: tuple[str, ...]


@contextmanager
def readonly_transaction(
    session: Session,
    *,
    timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS,
) -> Iterator[Connection]:
    """Open a dedicated PostgreSQL connection in a ``READ ONLY`` transaction.

    Because the request session already executed ``SELECT`` for workspace lookup,
    opening a fresh connection from the same bind (inheriting any
    ``schema_translate_map`` used by tests) lets PostgreSQL enforce
    ``SET TRANSACTION READ ONLY`` cleanly before any statement executes.
    """

    bounded_timeout = max(100, min(int(timeout_ms), 30_000))
    bind = session.get_bind()
    with bind.connect() as conn:
        with conn.begin():
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text(f"SET LOCAL statement_timeout = {bounded_timeout}"))
            yield conn


def execute_readonly_select(conn: Connection, stmt: Select):
    """Guardrail ensuring only backend-constructed SQLAlchemy ``Select`` objects run."""

    if not isinstance(stmt, Select):
        raise QueryExecutionError(
            "write_operation_forbidden",
            "Only read-only SELECT queries are permitted.",
            status_code=400,
        )
    return conn.execute(stmt)


def execute_validated_plan(
    session: Session,
    workspace_id: UUID,
    validated: ValidatedPlan,
    *,
    timeout_ms: int = DEFAULT_STATEMENT_TIMEOUT_MS,
) -> ExecutionResult:
    started = time.perf_counter()
    compiled = compile_plan(validated, workspace_id)
    warnings = list(validated.warnings)

    try:
        with readonly_transaction(session, timeout_ms=timeout_ms) as conn:
            # 1. Dynamic join fan-out check on actual stored trimmed keys.
            for table_name, column_name, fanout_stmt in compiled.fanout_checks:
                dup = execute_readonly_select(conn, fanout_stmt).first()
                if dup is not None:
                    raise QueryExecutionError(
                        "unsafe_join_fanout",
                        (
                            f"Cannot safely join to '{table_name}' on '{column_name}': "
                            f"key value '{dup[0]}' appears {dup[1]} times, which would cause row fan-out "
                            "and inflate results."
                        ),
                        clarification=True,
                    )

            # 2. Dynamic ambiguous slash-date check when user did not specify date_order.
            effective_date_order = validated.plan.date_order
            if effective_date_order is None and compiled.date_ambiguity_checks:
                for table_name, column_name, probe_stmt in compiled.date_ambiguity_checks:
                    probe = execute_readonly_select(conn, probe_stmt).mappings().one()
                    ambig = int(probe["ambiguous_count"] or 0)
                    mdy = int(probe["mdy_count"] or 0)
                    dmy = int(probe["dmy_count"] or 0)
                    if mdy > 0 and dmy > 0:
                        raise QueryExecutionError(
                            "ambiguous_date_format",
                            (
                                f"Column '{column_name}' in '{table_name}' mixes month-first and day-first "
                                "slash date formats and cannot be interpreted reliably."
                            ),
                            clarification=True,
                        )
                    if ambig > 0 and mdy == 0 and dmy == 0:
                        raise QueryExecutionError(
                            "ambiguous_date_format",
                            (
                                f"Column '{column_name}' in '{table_name}' contains {ambig} ambiguous slash date(s) "
                                "that could be month-first (MM/DD/YYYY) or day-first (DD/MM/YYYY). "
                                "Please confirm which date format to use."
                            ),
                            clarification=True,
                            options=("Use month-first (MM/DD/YYYY)", "Use day-first (DD/MM/YYYY)"),
                        )
                    if ambig > 0 and mdy > 0 and dmy == 0:
                        effective_date_order = "mdy"
                        warnings.append(
                            f"Inferred month-first (MM/DD/YYYY) format for '{column_name}' in '{table_name}' "
                            "from unambiguous slash dates in the same column."
                        )
                    elif ambig > 0 and dmy > 0 and mdy == 0:
                        effective_date_order = "dmy"
                        warnings.append(
                            f"Inferred day-first (DD/MM/YYYY) format for '{column_name}' in '{table_name}' "
                            "from unambiguous slash dates in the same column."
                        )

            if effective_date_order != validated.plan.date_order:
                compiled = compile_plan(validated, workspace_id, effective_date_order=effective_date_order)

            # 3. Financial currency correctness audits BEFORE accepting aggregated figures.
            missing_ccy_total = 0
            ambig_ccy_total = 0
            invalid_ccy_total = 0
            conflict_ccy_total = 0
            currencies_observed: list[str] = []

            for ctx, audit_stmt, distinct_stmt in compiled.currency_checks:
                audit = execute_readonly_select(conn, audit_stmt).mappings().one()
                valid_rows = int(audit["valid_amount_rows"] or 0)
                missing_ccy = int(audit["missing_currency_rows"] or 0)
                ambig_ccy = int(audit["ambiguous_currency_rows"] or 0)
                invalid_ccy = int(audit["invalid_currency_rows"] or 0)
                conflict_ccy = int(audit["conflicting_currency_rows"] or 0)
                missing_ccy_total += missing_ccy
                ambig_ccy_total += ambig_ccy
                invalid_ccy_total += invalid_ccy
                conflict_ccy_total += conflict_ccy

                distinct_rows = execute_readonly_select(conn, distinct_stmt).scalars().all()
                distinct_codes = sorted({str(code) for code in distinct_rows if code})
                for code in distinct_codes:
                    if code not in currencies_observed:
                        currencies_observed.append(code)

                if valid_rows == 0:
                    continue

                if conflict_ccy > 0:
                    raise QueryExecutionError(
                        "conflicting_currency",
                        (
                            f"{conflict_ccy} row(s) in '{ctx.table.name}' have an embedded currency symbol in "
                            f"'{ctx.amount_column.source_name}' that conflicts with the currency column. "
                            "Relay will not aggregate conflicting currency records."
                        ),
                        clarification=True,
                    )

                if ambig_ccy > 0 and ctx.currency_filtered_to is None:
                    raise QueryExecutionError(
                        "ambiguous_currency",
                        (
                            f"{ambig_ccy} row(s) in '{ctx.table.name}' use an ambiguous currency symbol (such as '$') "
                            "without an explicit ISO currency column (e.g. USD, CAD, AUD). "
                            "Please confirm the currency or add an ISO currency column before aggregating."
                        ),
                        clarification=True,
                    )

                if invalid_ccy > 0 and ctx.currency_filtered_to is None:
                    raise QueryExecutionError(
                        "invalid_currency",
                        (
                            f"{invalid_ccy} row(s) in '{ctx.table.name}' contain an unrecognised currency value. "
                            "Relay will not aggregate records with unknown currencies."
                        ),
                        clarification=True,
                    )

                if not ctx.currency_grouped and ctx.currency_filtered_to is None:
                    if len(distinct_codes) > 1:
                        codes_list = ", ".join(distinct_codes)
                        raise QueryExecutionError(
                            "mixed_currencies",
                            (
                                f"Matching rows in '{ctx.table.name}' contain multiple currencies ({codes_list}). "
                                "Mixed currencies cannot be aggregated together without conversion. "
                                "Specify a single currency or ask for a breakdown grouped by currency."
                            ),
                            clarification=True,
                            options=tuple(
                                [f"Filter to {code}" for code in distinct_codes[:4]]
                                + ["Group results by currency"]
                            ),
                        )
                    if missing_ccy > 0 and len(distinct_codes) >= 1:
                        raise QueryExecutionError(
                            "missing_currency",
                            (
                                f"{missing_ccy} row(s) in '{ctx.table.name}' are missing a currency value while "
                                f"other rows specify {', '.join(distinct_codes)}. "
                                "Relay will not combine rows with and without a known currency."
                            ),
                            clarification=True,
                        )
                    if missing_ccy > 0 and len(distinct_codes) == 0 and ctx.currency_column is not None:
                        warnings.append(
                            f"{missing_ccy} row(s) in '{ctx.table.name}' have no currency specified in '{ctx.currency_column.source_name}'."
                        )
                elif ctx.currency_grouped and missing_ccy > 0:
                    warnings.append(
                        f"{missing_ccy} row(s) in '{ctx.table.name}' have a missing currency and are grouped separately."
                    )

            # 4. Run matched count, grouped count, exclusion accounting, and main SELECT.
            matched_count = int(execute_readonly_select(conn, compiled.matched_count_select).scalar_one() or 0)
            grouped_count = (
                int(execute_readonly_select(conn, compiled.grouped_count_select).scalar_one() or 0)
                if compiled.grouped_count_select is not None
                else matched_count
            )

            invalid_numeric_total = 0
            invalid_date_total = 0
            invalid_bool_total = 0
            formula_total = 0
            null_empty_total = 0

            for table_name, column_name, excl_stmt in compiled.exclusion_checks:
                excl = execute_readonly_select(conn, excl_stmt).mappings().one()
                inv_num = int(excl["invalid_numeric"] or 0)
                inv_date = int(excl["invalid_date"] or 0)
                inv_bool = int(excl["invalid_boolean"] or 0)
                formulas = int(excl["formula_cells"] or 0)
                nulls = int(excl["null_or_empty"] or 0)
                invalid_numeric_total += inv_num
                invalid_date_total += inv_date
                invalid_bool_total += inv_bool
                formula_total += formulas
                null_empty_total += nulls

                if inv_num > 0:
                    warnings.append(
                        f"Excluded {inv_num} row(s) with invalid numeric values in '{table_name}.{column_name}'."
                    )
                if inv_date > 0:
                    warnings.append(
                        f"Excluded {inv_date} row(s) with invalid date values in '{table_name}.{column_name}'."
                    )
                if inv_bool > 0:
                    warnings.append(
                        f"Excluded {inv_bool} row(s) with invalid boolean values in '{table_name}.{column_name}'."
                    )
                if formulas > 0:
                    warnings.append(
                        f"Excluded {formulas} un-evaluated formula cell(s) in '{table_name}.{column_name}'."
                    )

            raw_rows = execute_readonly_select(conn, compiled.main_select).mappings().all()
            limit = validated.plan.limit
            truncated = len(raw_rows) > limit
            kept_rows = raw_rows[:limit]
            serialized_rows = tuple(
                {key: _serialize_value(value) for key, value in row.items()}
                for row in kept_rows
            )

            if truncated:
                warnings.append(f"Results were truncated to the first {limit} row(s) out of {grouped_count}.")

            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            return ExecutionResult(
                rows=serialized_rows,
                matched_record_count=matched_count,
                total_row_count=grouped_count,
                truncated=truncated,
                duration_ms=duration_ms,
                statement_timeout_ms=timeout_ms,
                exclusions=ExclusionCounts(
                    invalid_numeric=invalid_numeric_total,
                    invalid_date=invalid_date_total,
                    invalid_boolean=invalid_bool_total,
                    formula_cells=formula_total,
                    null_or_empty=null_empty_total,
                    missing_currency=missing_ccy_total,
                    ambiguous_currency=ambig_ccy_total,
                    invalid_currency=invalid_ccy_total,
                    conflicting_currency=conflict_ccy_total,
                ),
                warnings=tuple(dict.fromkeys(warnings)),
                currencies_observed=tuple(currencies_observed),
            )
    except QueryExecutionError:
        raise
    except (OperationalError, DBAPIError) as exc:
        if _is_timeout_error(exc):
            raise QueryExecutionError(
                "query_timeout",
                f"The query exceeded the {timeout_ms} ms execution time limit. Try narrowing the filters or date range.",
                status_code=504,
            ) from exc
        if _is_readonly_error(exc):
            raise QueryExecutionError(
                "write_operation_forbidden",
                "Write operations are blocked by the read-only structured query engine.",
                status_code=400,
            ) from exc
        raise QueryExecutionError(
            "query_execution_failed",
            "The structured query could not be executed safely.",
            status_code=500,
        ) from exc


def _serialize_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, Decimal):
        rendered = format(value.quantize(Decimal("0.01")) if abs(value.as_tuple().exponent) > 6 else value, "f")
        if "." in rendered:
            rendered = rendered.rstrip("0").rstrip(".")
        return float(rendered) if "." in rendered else int(rendered)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def _is_timeout_error(exc: BaseException) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate == "57014":
        return True
    text_msg = str(exc).lower()
    return "statement timeout" in text_msg or "querycanceled" in text_msg


def _is_readonly_error(exc: BaseException) -> bool:
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate == "25006":
        return True
    return "read-only transaction" in str(exc).lower()
