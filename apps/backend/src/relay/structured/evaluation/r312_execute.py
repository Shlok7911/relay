"""Live Northstar checks for valuation purpose, disclosures, and triangulation refusal."""

from __future__ import annotations

from datetime import date
from time import perf_counter

from sqlalchemy.orm import Session

from relay.structured.evaluation.attribution import attribute
from relay.structured.evaluation.execute_grade import NumericalReport, _row
from relay.structured.evaluation.expectations import Expectation
from relay.structured.evaluation.fx_book_r311 import GovernedFixtureBook
from relay.structured.evaluation.ground_truth_r312 import indicative_usd_for_qar
from relay.structured.query.catalog_loader import load_workspace_catalog
from relay.structured.query.intelligence import try_answer_with_intelligence

_TODAY = date(2026, 12, 14)


def grade_r312_execution(session: Session, workspace_id, *, today=_TODAY) -> NumericalReport:
    catalog = load_workspace_catalog(session, workspace_id)
    book = GovernedFixtureBook()
    spot = indicative_usd_for_qar("100000")
    cases = (
        (
            "R312-INFO-QAR",
            "What is QAR 100000 in USD today?",
            "answered",
            ("indicative", "qcb", "official", "not a settlement", str(spot)),
        ),
        (
            "R312-MGMT-2025",
            "Show 2025 transaction expenditure in USD.",
            "answered",
            ("management-reporting", "not an accounting-approved", "complete", "USD", "frankfurter", "qcb"),
        ),
        (
            "R312-FIN-REPORT",
            "Show 2025 transaction expenditure in USD for financial reporting.",
            "answered",
            ("financial-reporting", "not an accounting-approved", "all 400", "USD"),
        ),
        (
            "R312-ACCOUNTING",
            "What is the accounting value of 2025 transaction expenditure in USD?",
            "unsupported",
            ("accounting", "not configured"),
        ),
        (
            "R312-SETTLEMENT",
            "What is the settlement amount for 2025 transaction expenditure in USD?",
            "unsupported",
            ("settlement", "official buy"),
        ),
        (
            "R312-QAR-SGD",
            "What is QAR 1000 in SGD today?",
            "unsupported",
            ("were not combined", "triangulation"),
        ),
    )
    failures = []
    results = []
    failed_cases: set[str] = set()
    evaluated = 0
    for case_id, question, status, phrases in cases:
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
        turn = _grade(case_id, question, status, phrases, response)
        if case_id == "R312-QAR-SGD" and response is not None and response.valuation is not None:
            if response.valuation.outcome == "approved":
                turn.append(attribute(case_id, question, "currency_failure", "refused", "approved", response.answer))
        if case_id == "R312-INFO-QAR" and response is not None and response.valuation is not None:
            if response.valuation.purpose != "informational" or response.valuation.suitable is not True:
                turn.append(
                    attribute(case_id, question, "synthesis_failure", "informational", response.valuation.purpose, response.answer)
                )
        if case_id == "R312-FIN-REPORT" and response is not None and response.conversion is not None:
            if not response.conversion.complete:
                turn.append(attribute(case_id, question, "currency_failure", "complete", "partial", response.answer))
        if case_id == "R312-ACCOUNTING" and response is not None and response.valuation is not None:
            if response.valuation.outcome not in {"policy_missing", "rate_type_incompatible", "provider_unavailable"}:
                turn.append(
                    attribute(case_id, question, "synthesis_failure", "policy_missing", response.valuation.outcome, response.answer)
                )
            if response.rows:
                turn.append(attribute(case_id, question, "currency_failure", "no rows", str(response.rows), response.answer))
        if turn:
            failures.extend(turn)
            failed_cases.add(case_id)
        results.append(
            _row(
                Expectation(
                    case_id=case_id,
                    turn=0,
                    status=status,
                    kind="message",
                    methodology="R3.12 valuation governance",
                    disclosures=phrases,
                ),
                question,
                response.status if response is not None else "missing",
                response.answer if response is not None else "",
                ok=not turn,
            )
        )
    follow = _follow(session, workspace_id, catalog, book, today)
    evaluated += 1
    if follow:
        failures.extend(follow)
        failed_cases.add("R312-FOLLOW-UP")
    results.append(
        _row(
            Expectation(
                case_id="R312-FOLLOW-UP",
                turn=1,
                status="answered",
                kind="message",
                methodology="Follow-up keeps valuation purpose and reporting currency",
            ),
            "by department",
            "answered" if not follow else "failed",
            "",
            ok=not follow,
        )
    )
    return NumericalReport(
        evaluated=evaluated,
        passed=sum(1 for item in results if item["ok"]),
        failed=len(failed_cases),
        failures=failures,
        case_results=results,
    )


def _grade(case_id, question, status, phrases, response):
    if response is None:
        return [attribute(case_id, question, "plan_failure", status, "deferred", "intelligence deferred")]
    found = []
    if response.status != status:
        found.append(attribute(case_id, question, "plan_failure", status, response.status, response.answer))
        return found
    lowered = (response.answer or "").lower()
    for phrase in phrases:
        if phrase.lower() not in lowered:
            found.append(attribute(case_id, question, "synthesis_failure", phrase, response.answer, "missing disclosure"))
    return found


def _follow(session, workspace_id, catalog, book, today):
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
        return [attribute("R312-FOLLOW-UP", "by department", "plan_failure", "continuity", "missing", "")]
    if first.continuity.valuation_purpose != "management_reporting":
        return [
            attribute(
                "R312-FOLLOW-UP",
                "by department",
                "synthesis_failure",
                "management_reporting",
                str(first.continuity.valuation_purpose),
                first.answer,
            )
        ]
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
        return [attribute("R312-FOLLOW-UP", "by department", "plan_failure", "answered", "missing", "")]
    failures = []
    if second.conversion.target_currency != "USD":
        failures.append(attribute("R312-FOLLOW-UP", "by department", "currency_failure", "USD", second.conversion.target_currency, second.answer))
    if not second.conversion.complete:
        failures.append(attribute("R312-FOLLOW-UP", "by department", "currency_failure", "complete", "partial", second.answer))
    if second.valuation is None or second.valuation.purpose != "management_reporting":
        failures.append(
            attribute(
                "R312-FOLLOW-UP",
                "by department",
                "synthesis_failure",
                "management_reporting",
                "" if second.valuation is None else second.valuation.purpose,
                second.answer,
            )
        )
    lowered = second.answer.lower()
    if "complete" not in lowered or "usd" not in lowered:
        failures.append(attribute("R312-FOLLOW-UP", "by department", "synthesis_failure", "complete USD", second.answer, "missing"))
    return failures
