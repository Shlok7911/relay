"""R3.10 numerical grading against independent converted Northstar totals."""

from __future__ import annotations

from datetime import date
from time import perf_counter
from uuid import UUID

from sqlalchemy.orm import Session

from relay.structured.evaluation.attribution import attribute
from relay.structured.evaluation.execute_grade import NumericalReport, _observe, _row
from relay.structured.evaluation.expectations import Expectation
from relay.structured.evaluation.fx_book import FixtureRateBook
from relay.structured.evaluation.ground_truth_fx import converted_operating_facts, converted_transaction_facts
from relay.structured.evaluation.normalize import compare_facts
from relay.structured.query.catalog_loader import load_workspace_catalog
from relay.structured.query.intelligence import try_answer_with_intelligence

_TODAY = date(2026, 12, 14)


def r310_cases() -> tuple[tuple[str, str, Expectation], ...]:
    year_facts, _excluded = converted_transaction_facts(year=2025, target="USD")
    quarter_facts, _ = converted_transaction_facts(year=2025, target="USD", grain="quarter")
    dept_facts, _ = converted_transaction_facts(year=2025, target="USD", by_department=True)
    eng_facts, _ = converted_transaction_facts(year=2025, target="USD", department="Engineering")
    opex = converted_operating_facts(year=2025, target="EUR")
    return (
        (
            "FX-2025-USD",
            "Show 2025 transaction expenditure in USD.",
            Expectation(
                case_id="FX-2025-USD",
                turn=0,
                status="answered",
                kind="aggregate",
                methodology="Historical Frankfurter conversion of ledger amounts to USD.",
                facts=year_facts,
                disclosures=("frankfurter", "historical", "USD", "reference"),
                dataset_hints=("expense",),
            ),
        ),
        (
            "FX-2025-Q-USD",
            "Break 2025 expenditure into quarters in USD.",
            Expectation(
                case_id="FX-2025-Q-USD",
                turn=0,
                status="answered",
                kind="aggregate",
                methodology="Historical conversion grouped by transaction quarter.",
                facts=quarter_facts,
                disclosures=("frankfurter", "quarter", "USD"),
                dataset_hints=("expense",),
            ),
        ),
        (
            "FX-2025-DEPT-USD",
            "Show 2025 transaction expenditure by department in USD.",
            Expectation(
                case_id="FX-2025-DEPT-USD",
                turn=0,
                status="answered",
                kind="aggregate",
                methodology="Historical conversion grouped by department.",
                facts=dept_facts,
                disclosures=("department", "USD"),
                dataset_hints=("expense",),
            ),
        ),
        (
            "FX-2025-ENG-USD",
            "Show 2025 Engineering transaction expenditure in USD.",
            Expectation(
                case_id="FX-2025-ENG-USD",
                turn=0,
                status="answered",
                kind="aggregate",
                methodology="Filtered Engineering ledger converted historically to USD.",
                facts=eng_facts,
                disclosures=("Engineering", "USD"),
                dataset_hints=("expense",),
            ),
        ),
        (
            "FX-OPEX-EUR",
            "Show 2025 operating expenses in EUR.",
            Expectation(
                case_id="FX-OPEX-EUR",
                turn=0,
                status="answered",
                kind="aggregate",
                methodology="Operating expenses recorded in USD converted on quarter-end reference rates.",
                facts=opex,
                disclosures=("operating", "EUR", "reference"),
                dataset_hints=("financial",),
            ),
        ),
        (
            "FX-BUDGET-QAR",
            "What is the Engineering quarterly budget in QAR?",
            Expectation(
                case_id="FX-BUDGET-QAR",
                turn=0,
                status="clarification_needed",
                kind="message",
                methodology="Budget currency is unknown; FX cannot invent it.",
                disclosures=("currency",),
            ),
        ),
        (
            "FX-QAR-SPOT",
            "What is QAR 100000 in USD today?",
            Expectation(
                case_id="FX-QAR-SPOT",
                turn=0,
                status="unsupported",
                kind="message",
                methodology="Frankfurter does not publish QAR.",
                disclosures=("rate",),
            ),
        ),
    )


def grade_r310_execution(session: Session, workspace_id: UUID, *, today: date = _TODAY) -> NumericalReport:
    catalog = load_workspace_catalog(session, workspace_id)
    book = FixtureRateBook()
    failures = []
    results = []
    evaluated = 0
    failed_cases: set[str] = set()
    for case_id, question, expected in r310_cases():
        evaluated += 1
        response = try_answer_with_intelligence(
            session,
            workspace_id,
            question,
            catalog,
            started=perf_counter(),
            today=today,
            rates=book,
        )
        if response is None:
            item = attribute(case_id, question, "plan_failure", expected.status, "deferred", "intelligence deferred")
            failures.append(item)
            failed_cases.add(case_id)
            results.append(_row(expected, question, "deferred", item.evidence, ok=False))
            continue
        turn_failures = []
        if response.status != expected.status:
            turn_failures.append(
                attribute(case_id, question, "plan_failure", expected.status, response.status, response.answer)
            )
        else:
            lowered = (response.answer or "").lower()
            for phrase in expected.disclosures:
                if phrase.lower() not in lowered:
                    turn_failures.append(
                        attribute(case_id, question, "synthesis_failure", phrase, response.answer, "missing disclosure")
                    )
            if expected.kind == "aggregate" and expected.facts:
                observed = _observe(response.rows, expected.kind)
                try:
                    deltas = compare_facts(expected.facts, observed)
                except ValueError as exc:
                    turn_failures.append(
                        attribute(case_id, question, "aggregation_failure", "unique groups", str(exc), str(exc))
                    )
                    deltas = []
                for delta in deltas:
                    turn_failures.append(
                        attribute(case_id, question, "sql_failure", delta.expected, delta.actual, delta.kind)
                    )
                if response.conversion is None:
                    turn_failures.append(
                        attribute(case_id, question, "synthesis_failure", "conversion provenance", "missing", response.answer)
                    )
                elif "QAR" not in "".join(response.conversion.missing_rate_currencies) and case_id == "FX-2025-USD":
                    if "QAR" not in {item.currency for item in response.conversion.original_breakdown if item.excluded}:
                        turn_failures.append(
                            attribute(
                                case_id,
                                question,
                                "currency_failure",
                                "QAR excluded",
                                str(response.conversion.missing_rate_currencies),
                                "QAR is not a Frankfurter currency and must not be converted silently.",
                            )
                        )
        if turn_failures:
            failures.extend(turn_failures)
            failed_cases.add(case_id)
        results.append(
            _row(
                expected,
                question,
                response.status,
                response.answer,
                ok=not turn_failures,
                matched=response.matched_record_count,
            )
        )
    return NumericalReport(
        evaluated=evaluated,
        passed=sum(1 for item in results if item["ok"]),
        failed=len(failed_cases),
        failures=failures,
        case_results=results,
    )
