"""R3.11 numerical grading. Expected totals are not produced by relay.fx.convert."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from time import perf_counter
from uuid import UUID

from sqlalchemy.orm import Session

from relay.structured.evaluation.attribution import attribute
from relay.structured.evaluation.execute_grade import NumericalReport, _observe, _row
from relay.structured.evaluation.expectations import Expectation
from relay.structured.evaluation.fx_book_r311 import GovernedFixtureBook
from relay.structured.evaluation.ground_truth_r311 import QCB_USD_PER_QAR, covered_transaction_facts
from relay.structured.evaluation.normalize import compare_facts
from relay.structured.query.catalog_loader import load_workspace_catalog
from relay.structured.query.intelligence import try_answer_with_intelligence

_TODAY = date(2026, 12, 14)


def r311_cases() -> tuple[tuple[str, str, Expectation, dict], ...]:
    year_facts, _excluded, year_counts = covered_transaction_facts(year=2025, target="USD")
    quarter_facts, _, _ = covered_transaction_facts(year=2025, target="USD", grain="quarter")
    dept_facts, _, _ = covered_transaction_facts(year=2025, target="USD", by_department=True)
    eng_facts, _, _ = covered_transaction_facts(year=2025, target="USD", department="Engineering")
    eur_facts, eur_excluded, _ = covered_transaction_facts(year=2025, target="EUR")
    spot = (Decimal("100000") * QCB_USD_PER_QAR).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return (
        (
            "R311-2025-USD",
            "Show 2025 transaction expenditure in USD.",
            Expectation(
                case_id="R311-2025-USD",
                turn=0,
                status="answered",
                kind="aggregate",
                methodology="Historical Frankfurter rates plus the QCB USD/QAR buy rate.",
                facts=year_facts,
                disclosures=("frankfurter", "qcb", "historical", "USD", "reference", "complete"),
            ),
            year_counts,
        ),
        (
            "R311-2025-Q-USD",
            "Break 2025 expenditure into quarters in USD.",
            Expectation(
                case_id="R311-2025-Q-USD",
                turn=0,
                status="answered",
                kind="aggregate",
                methodology="Quarterly historical conversion including QAR.",
                facts=quarter_facts,
                disclosures=("quarter", "USD", "qcb"),
            ),
            {},
        ),
        (
            "R311-2025-DEPT-USD",
            "Show 2025 transaction expenditure by department in USD.",
            Expectation(
                case_id="R311-2025-DEPT-USD",
                turn=0,
                status="answered",
                kind="aggregate",
                methodology="Department conversion keeps exclusions in the provenance.",
                facts=dept_facts,
                disclosures=("department", "USD", "complete"),
            ),
            {},
        ),
        (
            "R311-2025-ENG-USD",
            "Show 2025 Engineering transaction expenditure in USD.",
            Expectation(
                case_id="R311-2025-ENG-USD",
                turn=0,
                status="answered",
                kind="aggregate",
                methodology="Engineering filter converted with the same rates.",
                facts=eng_facts,
                disclosures=("Engineering", "USD"),
            ),
            {},
        ),
        (
            "R311-2025-EUR",
            "Show 2025 transaction expenditure in EUR.",
            Expectation(
                case_id="R311-2025-EUR",
                turn=0,
                status="answered",
                kind="aggregate",
                methodology="QAR has no frozen EUR leg, so those rows stay excluded.",
                facts=eur_facts,
                disclosures=("partial", "QAR", "EUR", "not the complete"),
            ),
            {"excluded_currencies": tuple(sorted(eur_excluded))},
        ),
        (
            "R311-QAR-SPOT",
            "What is QAR 100000 in USD today?",
            Expectation(
                case_id="R311-QAR-SPOT",
                turn=0,
                status="answered",
                kind="message",
                methodology="Current QCB buy rate, labelled indicative.",
                disclosures=("indicative", "qcb", "official", str(spot)),
            ),
            {"spot": format(spot, "f")},
        ),
    )


def grade_r311_execution(session: Session, workspace_id: UUID, *, today: date = _TODAY) -> NumericalReport:
    catalog = load_workspace_catalog(session, workspace_id)
    book = GovernedFixtureBook()
    failures = []
    results = []
    failed_cases: set[str] = set()
    evaluated = 0
    for case_id, question, expected, extra in r311_cases():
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
        turn_failures = _grade_turn(case_id, question, expected, extra, response)
        if turn_failures:
            failures.extend(turn_failures)
            failed_cases.add(case_id)
        results.append(
            _row(
                expected,
                question,
                response.status if response is not None else "deferred",
                response.answer if response is not None else "",
                ok=not turn_failures,
                matched=response.matched_record_count if response is not None else None,
            )
        )
    follow_failures = _follow_up(session, workspace_id, catalog, book, today)
    evaluated += 1
    if follow_failures:
        failures.extend(follow_failures)
        failed_cases.add("R311-FOLLOW-UP")
    results.append(
        {
            "case_id": "R311-FOLLOW-UP",
            "ok": not follow_failures,
            "question": "Follow-up: by department",
        }
    )
    return NumericalReport(
        evaluated=evaluated,
        passed=sum(1 for item in results if item["ok"]),
        failed=len(failed_cases),
        failures=failures,
        case_results=results,
    )


def _grade_turn(case_id, question, expected, extra, response):
    if response is None:
        return [attribute(case_id, question, "plan_failure", expected.status, "deferred", "intelligence deferred")]
    found = []
    if response.status != expected.status:
        found.append(attribute(case_id, question, "plan_failure", expected.status, response.status, response.answer))
        return found
    lowered = (response.answer or "").lower()
    for phrase in expected.disclosures:
        if phrase.lower() not in lowered:
            found.append(attribute(case_id, question, "synthesis_failure", phrase, response.answer, "missing disclosure"))
    if expected.kind == "aggregate" and expected.facts:
        observed = _observe(response.rows, expected.kind)
        try:
            deltas = compare_facts(expected.facts, observed)
        except ValueError as exc:
            found.append(attribute(case_id, question, "aggregation_failure", "unique groups", str(exc), str(exc)))
            deltas = []
        for delta in deltas:
            found.append(attribute(case_id, question, "sql_failure", delta.expected, delta.actual, delta.kind))
        conversion = response.conversion
        if conversion is None:
            found.append(attribute(case_id, question, "synthesis_failure", "conversion", "missing", response.answer))
        elif case_id == "R311-2025-USD":
            if not conversion.complete:
                found.append(attribute(case_id, question, "currency_failure", "complete", "partial", response.answer))
            if "qcb" not in conversion.providers or "frankfurter" not in conversion.providers:
                found.append(
                    attribute(case_id, question, "currency_failure", "frankfurter+qcb", str(conversion.providers), "providers")
                )
            if conversion.excluded_row_count != 0:
                found.append(
                    attribute(
                        case_id,
                        question,
                        "currency_failure",
                        "0 excluded",
                        str(conversion.excluded_row_count),
                        "QAR should convert",
                    )
                )
            if extra.get("source") and conversion.source_row_count != extra["source"]:
                found.append(
                    attribute(
                        case_id,
                        question,
                        "aggregation_failure",
                        str(extra["source"]),
                        str(conversion.source_row_count),
                        "source row count",
                    )
                )
        elif case_id == "R311-2025-EUR":
            if conversion is None:
                return found
            if conversion.complete:
                found.append(attribute(case_id, question, "currency_failure", "partial", "complete", response.answer))
            if "QAR" not in conversion.missing_rate_currencies:
                found.append(attribute(case_id, question, "currency_failure", "QAR excluded", str(conversion.missing_rate_currencies), "eur"))
    return found


def _follow_up(session, workspace_id, catalog, book, today):
    first = try_answer_with_intelligence(
        session,
        workspace_id,
        "Show 2025 transaction expenditure in USD.",
        catalog,
        started=perf_counter(),
        today=today,
        rates=book,
    )
    if first is None or first.continuity is None or first.conversion is None:
        return [attribute("R311-FOLLOW-UP", "by department", "plan_failure", "continuity", "missing", "")]
    second = try_answer_with_intelligence(
        session,
        workspace_id,
        "Show 2025 transaction expenditure in USD.\nFollow-up: by department",
        catalog,
        started=perf_counter(),
        today=today,
        rates=book,
        memory=first.continuity,
    )
    if second is None or second.conversion is None:
        return [attribute("R311-FOLLOW-UP", "by department", "plan_failure", "answered", "missing", "")]
    failures = []
    if second.conversion.target_currency != "USD":
        failures.append(attribute("R311-FOLLOW-UP", "by department", "currency_failure", "USD", second.conversion.target_currency, second.answer))
    if not second.conversion.complete:
        failures.append(attribute("R311-FOLLOW-UP", "by department", "currency_failure", "complete", "partial", second.answer))
    if "complete" not in second.answer.lower():
        failures.append(attribute("R311-FOLLOW-UP", "by department", "synthesis_failure", "complete", second.answer, "missing completeness"))
    expected, _, _ = covered_transaction_facts(year=2025, target="USD", by_department=True)
    try:
        deltas = compare_facts(expected, _observe(second.rows, "aggregate"))
    except ValueError as exc:
        return failures + [attribute("R311-FOLLOW-UP", "by department", "aggregation_failure", "groups", str(exc), str(exc))]
    for delta in deltas:
        failures.append(attribute("R311-FOLLOW-UP", "by department", "sql_failure", delta.expected, delta.actual, delta.kind))
    return failures
