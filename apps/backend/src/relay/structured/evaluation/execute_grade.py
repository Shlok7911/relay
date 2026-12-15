"""Level 3 and level 4 grading against an executed structured query.

Expected figures come from expectations.py. The query itself is the production
intelligence path, which runs the existing compiler and read-only executor.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from time import perf_counter
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from relay.structured.evaluation.attribution import AttributedFailure, attribute
from relay.structured.evaluation.cases import benchmark_cases
from relay.structured.evaluation.expectations import Expectation, expectation_for
from relay.structured.evaluation.ground_truth import SourceFact
from relay.structured.evaluation.normalize import (
    combined_currency_total,
    compare_amount_multiset,
    compare_facts,
    money_tokens,
    parse_amount,
    parse_count,
)
from relay.structured.query.catalog_loader import load_workspace_catalog
from relay.structured.query.intelligence import try_answer_with_intelligence

_TODAY = date(2026, 12, 14)


@dataclass
class NumericalReport:
    evaluated: int
    passed: int
    failed: int
    failures: list[AttributedFailure] = field(default_factory=list)
    case_results: list[dict[str, object]] = field(default_factory=list)


@contextmanager
def benchmark_headcount(session: Session, workspace_id: UUID) -> Iterator[str]:
    """Point the numerical benchmark at employee_reference, then restore the workspace.

    The three headcount cases expect the employee_reference counts. An unconfigured
    workspace correctly asks for clarification, so the benchmark declares the source
    for the run and puts the previous setting back before it returns.
    """

    from relay.models.structured import StructuredDataset
    from relay.structured.governance import resolve_headcount_source, set_headcount_source

    previous = resolve_headcount_source(session, workspace_id)
    datasets = session.scalars(
        select(StructuredDataset).where(StructuredDataset.workspace_id == workspace_id)
    ).all()
    match = next((item for item in datasets if "employee_reference" in item.name.lower()), None)
    if match is None:
        raise RuntimeError(
            "employee_reference is not loaded, so the headcount benchmark cannot declare its source."
        )
    set_headcount_source(session, workspace_id, match.id)
    try:
        yield match.name
    finally:
        if previous.status == "configured" and previous.dataset_id is not None:
            set_headcount_source(session, workspace_id, previous.dataset_id)
        else:
            set_headcount_source(session, workspace_id, None)
        session.commit()


def grade_execution(
    session: Session,
    workspace_id: UUID,
    *,
    today: date = _TODAY,
) -> NumericalReport:
    from relay.structured.governance import resolve_headcount_source

    catalog = load_workspace_catalog(session, workspace_id)
    headcount = resolve_headcount_source(session, workspace_id)
    headcount_dataset_id = headcount.dataset_id if headcount.status == "configured" else None
    headcount_unavailable_reason = headcount.reason if headcount.status == "unavailable" else None
    failures: list[AttributedFailure] = []
    results: list[dict[str, object]] = []
    evaluated = 0
    failed_cases: set[str] = set()
    for case in benchmark_cases():
        memory = None
        turns = [(0, case.question)]
        for index, follow in enumerate(case.follow_ups, start=1):
            turns.append((index, f"{case.question}\nFollow-up: {follow.question}"))
        for turn, question in turns:
            expected = expectation_for(case.id, turn)
            if expected is None:
                continue
            evaluated += 1
            try:
                response = try_answer_with_intelligence(
                    session,
                    workspace_id,
                    question,
                    catalog,
                    started=perf_counter(),
                    today=today,
                    memory=memory,
                    headcount_dataset_id=headcount_dataset_id,
                    headcount_unavailable_reason=headcount_unavailable_reason,
                )
            except Exception as exc:
                item = attribute(
                    case.id,
                    question,
                    "sql_failure",
                    expected.status,
                    type(exc).__name__,
                    str(exc),
                )
                failures.append(item)
                failed_cases.add(case.id)
                results.append(_row(expected, question, "error", item.evidence))
                memory = None
                continue
            if response is None:
                item = attribute(
                    case.id,
                    question,
                    "plan_failure",
                    expected.status,
                    "no structured result",
                    "Metric intelligence returned the question to the planner.",
                )
                failures.append(item)
                failed_cases.add(case.id)
                results.append(_row(expected, question, "deferred", item.evidence))
                memory = None
                continue
            memory = response.continuity or memory
            turn_failures = _grade_response(expected, question, response, turn=turn)
            if turn_failures:
                failures.extend(turn_failures)
                failed_cases.add(case.id)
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
        passed=evaluated - sum(1 for item in results if not item["ok"]),
        failed=len(failed_cases),
        failures=failures,
        case_results=results,
    )


def _grade_response(expected: Expectation, question: str, response, *, turn: int) -> list[AttributedFailure]:
    failures: list[AttributedFailure] = []

    def fail(kind: str, exp: object, actual: object, evidence: str) -> None:
        if turn > 0 and kind in {"metric_failure", "temporal_failure", "filter_failure", "dataset_failure"}:
            kind = "context_failure"
        failures.append(attribute(expected.case_id, question, kind, exp, actual, evidence))

    if response.status != expected.status:
        if (
            expected.allow_dataset_clarification
            and response.status == "clarification_needed"
            and "more than one dataset" in (response.answer or "").lower()
        ):
            return failures
        kind = "intent_failure" if expected.kind == "message" else "plan_failure"
        fail(kind, expected.status, response.status, response.answer)
        return failures
    if expected.kind == "message":
        _disclosures(expected, response.answer, fail)
        return failures
    names = [
        f"{item.dataset_name} {item.filename}".lower()
        for item in response.datasets_used
    ]
    for hint in expected.dataset_hints:
        if not any(hint in name for name in names):
            fail("dataset_failure", hint, names, "The executed datasets do not include the expected source.")
    if expected.no_variance:
        comparison = response.comparison
        calculated = bool(comparison and comparison.variance_calculated)
        comparable = bool(comparison and comparison.comparable)
        dirty = [
            row
            for row in response.rows
            if str(row.get("variance") or "").strip() or str(row.get("comparable") or "").lower() == "yes"
        ]
        if calculated or comparable or dirty:
            fail(
                "comparison_failure",
                "variance not calculated",
                f"calculated={calculated} comparable={comparable} dirty_rows={len(dirty)}",
                response.answer,
            )
    if expected.matched_count is not None and response.matched_record_count != expected.matched_count:
        fail(
            "sql_failure",
            f"matched {expected.matched_count}",
            f"matched {response.matched_record_count}",
            "The executed row count does not match the independent CSV count.",
        )
    observed = _observe(response.rows, expected.kind)
    observed = _fill_single_currency(observed, response.answer, expected.facts)
    if expected.kind == "rows":
        truncated = bool(response.execution and response.execution.truncated)
        if not truncated and expected.facts:
            for delta in compare_amount_multiset(expected.facts, observed):
                fail("sql_failure", delta.expected, delta.actual, delta.kind)
    elif expected.facts or observed:
        try:
            deltas = compare_facts(expected.facts, observed)
        except ValueError as exc:
            fail("aggregation_failure", "unique groups", str(exc), "Duplicate groups disagreed.")
            deltas = []
        for delta in deltas:
            kind = "aggregation_failure"
            if delta.kind in {"amount", "count"}:
                kind = "sql_failure"
            if delta.kind in {"missing_group", "extra_group"} and expected.kind == "comparison":
                kind = "comparison_failure"
            fail(kind, delta.expected, delta.actual, delta.kind)
    if any(item.failure_type in {"sql_failure", "aggregation_failure", "currency_failure", "comparison_failure"} for item in failures):
        return failures
    _answer_faithful(expected, response.answer, fail)
    return failures


def _disclosures(expected: Expectation, answer: str, fail) -> None:
    lowered = (answer or "").lower()
    for phrase in expected.disclosures:
        if phrase.lower() not in lowered:
            fail("synthesis_failure", phrase, answer, "A required limitation or label is missing from the answer.")


def _answer_faithful(expected: Expectation, answer: str, fail) -> None:
    _disclosures(expected, answer, fail)
    tokens = money_tokens(answer or "")
    allowed = {
        fact.keyed().amount
        for fact in expected.facts
        if fact.amount is not None
    }
    illegal = combined_currency_total(expected.facts)
    if illegal is not None and illegal in tokens:
        fail(
            "currency_failure",
            "separate currency totals",
            str(illegal),
            "The answer states a total that adds different currencies together.",
        )
    for token in tokens:
        if token not in allowed:
            fail("synthesis_failure", f"amounts {sorted(allowed)}", str(token), "The answer contains a figure that is not in the result.")
    amount_facts = [fact for fact in expected.facts if fact.amount is not None]
    if expected.kind in {"aggregate", "winners"} and 0 < len(amount_facts) <= 8:
        missing = [fact.keyed().amount for fact in amount_facts if fact.keyed().amount not in tokens]
        if missing:
            fail("synthesis_failure", missing, tokens, "The answer omits a calculated amount.")
    count_facts = [fact for fact in expected.facts if fact.count is not None]
    if 0 < len(count_facts) <= 8:
        for fact in count_facts:
            if not _contains_count(answer or "", fact.count or 0):
                fail("synthesis_failure", fact.count, answer, "The answer omits a calculated count.")


def _contains_count(text: str, count: int) -> bool:
    import re

    return re.search(rf"(?<!\d){count}(?!\d)", text) is not None


def _fill_single_currency(observed: list[SourceFact], answer: str, expected: tuple[SourceFact, ...]) -> list[SourceFact]:
    codes = {fact.keyed().currency for fact in expected if fact.currency}
    if len(codes) != 1 or any(fact.currency for fact in observed):
        return observed
    code = next(iter(codes))
    if code not in (answer or "").upper():
        return observed
    return [
        SourceFact(
            period=fact.period,
            group=fact.group,
            currency=code,
            amount=fact.amount,
            count=fact.count,
            side=fact.side,
        )
        for fact in observed
    ]


def _observe(rows: list[dict], kind: str) -> list[SourceFact]:
    facts: list[SourceFact] = []
    for row in rows:
        if kind == "comparison" or "left_amount" in row or "right_amount" in row:
            period = str(row.get("period") or "")
            group = str(row.get("group") or "")
            left = parse_amount(row.get("left_amount"))
            right = parse_amount(row.get("right_amount"))
            if left is not None:
                facts.append(
                    SourceFact(period=period, group=group, currency=str(row.get("left_currency") or ""), amount=left, side="left")
                )
            if right is not None:
                facts.append(
                    SourceFact(period=period, group=group, currency=str(row.get("right_currency") or ""), amount=right, side="right")
                )
            continue
        if kind == "winners":
            facts.append(
                SourceFact(
                    period=str(row.get("period") or ""),
                    group=str(row.get("group") or ""),
                    currency=str(row.get("currency") or ""),
                    amount=parse_amount(row.get("amount")),
                )
            )
            continue
        if kind == "rows":
            amount = parse_amount(row.get("amount"))
            if amount is None:
                amount = parse_amount(row.get("total_amount"))
            if amount is None:
                continue
            facts.append(SourceFact(currency=str(row.get("currency_code") or row.get("currency") or ""), amount=amount))
            continue
        count = parse_count(row.get("record_count"))
        amount = parse_amount(row.get("total_amount"))
        if count is None and amount is None:
            continue
        facts.append(
            SourceFact(
                period=_period(row),
                group=_group(row),
                currency=str(row.get("currency_code") or row.get("currency") or ""),
                amount=amount,
                count=count,
            )
        )
    return facts


def _period(row: dict) -> str:
    if row.get("period"):
        return str(row["period"])
    year = row.get("period_year")
    quarter = row.get("period_quarter")
    if year is not None and quarter is not None:
        return f"{year} {quarter}"
    if year is not None:
        return str(year)
    return ""


def _group(row: dict) -> str:
    for key in ("department", "vendor", "group"):
        value = row.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _row(expected: Expectation, question: str, status: str, answer: str, *, ok: bool = False, matched: int | None = None) -> dict[str, object]:
    return {
        "case_id": expected.case_id,
        "turn": expected.turn,
        "question": question,
        "expected_status": expected.status,
        "actual_status": status,
        "methodology": expected.methodology,
        "matched_record_count": matched,
        "ok": ok,
        "answer": answer,
    }
