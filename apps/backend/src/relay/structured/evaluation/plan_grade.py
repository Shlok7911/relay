"""Level 2 grading: the semantic plan, not the SQL text.

Two plans pass when they select the same metric, dataset, date column, filters,
aggregation, and grouping. Exact SQL equality is not required.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from relay.structured.evaluation.attribution import AttributedFailure, attribute
from relay.structured.evaluation.cases import BenchmarkCase, benchmark_cases
from relay.structured.evaluation.fixture import northstar_schema
from relay.structured.query.intelligence import build_plan, memory_from_understanding, understand_question

_TODAY = date(2026, 12, 14)


@dataclass
class PlanReport:
    total: int
    passed: int
    failed: int
    failures: list[AttributedFailure] = field(default_factory=list)


def grade_plans(*, today: date = _TODAY) -> PlanReport:
    catalog = northstar_schema()
    failures: list[AttributedFailure] = []
    cases = benchmark_cases()
    for case in cases:
        found = understand_question(case.question, catalog, today=today)
        failures.extend(_grade_one(case, case.question, found, turn=0))
        memory = memory_from_understanding(found)
        for follow in case.follow_ups:
            if memory is None:
                failures.append(
                    attribute(
                        case.id,
                        follow.question,
                        "context_failure",
                        "preserved context",
                        "no memory",
                        "The first turn did not produce memory that a follow-up can revalidate.",
                    )
                )
                continue
            followed = understand_question(
                f"{case.question}\nFollow-up: {follow.question}",
                catalog,
                today=today,
                memory=memory,
            )
            failures.extend(_grade_one(case, follow.question, followed, turn=1, expect=follow.expect))
            memory = memory_from_understanding(followed) or memory
    failed_ids = {item.case_id for item in failures}
    return PlanReport(
        total=len(cases),
        passed=len(cases) - len(failed_ids),
        failed=len(failed_ids),
        failures=failures,
    )


def _grade_one(case: BenchmarkCase, question: str, found, *, turn: int, expect=None) -> list[AttributedFailure]:
    target = expect or case.expect
    failures: list[AttributedFailure] = []

    def fail(kind: str, expected: object, actual: object, evidence: str) -> None:
        failures.append(attribute(case.id, question, kind, expected, actual, evidence))

    if found.action != target.action:
        fail("intent_failure", target.action, found.action, f"turn {turn}")
        return failures
    if target.action != "answer":
        return failures
    if found.metric_id != target.metric_id:
        fail("metric_failure", target.metric_id, found.metric_id, f"turn {turn}")
    if target.dataset is not None:
        actual = found.primary.table.dataset_name if found.primary is not None else None
        if actual != target.dataset:
            fail("dataset_failure", target.dataset, actual, f"turn {turn}")
    if target.date_dimension is not None:
        actual_dimension = None
        if found.primary is not None and found.primary.date_column is not None:
            actual_dimension = found.primary.date_column.source_name
        elif found.primary is not None and found.primary.period_year is not None:
            actual_dimension = found.primary.period_year.source_name
        if actual_dimension != target.date_dimension:
            fail("temporal_failure", target.date_dimension, actual_dimension, f"turn {turn}")
    if target.grain is not None and found.grain != target.grain:
        fail("temporal_failure", target.grain, found.grain, f"turn {turn} grain")
    if target.period_label is not None and found.period_label != target.period_label:
        fail("temporal_failure", target.period_label, found.period_label, f"turn {turn} period")
    if target.filter_kind is not None:
        matched = any(item.kind == target.filter_kind and item.value == target.filter_value for item in found.filters)
        if not matched:
            fail(
                "filter_failure",
                (target.filter_kind, target.filter_value),
                tuple((item.kind, item.operator, item.value) for item in found.filters),
                f"turn {turn}",
            )
    if target.group is not None and tuple(found.group_by) != target.group:
        fail("plan_failure", target.group, found.group_by, f"turn {turn} grouping")
    if found.comparison:
        if not found.bindings or not found.secondary:
            fail("plan_failure", "two comparison plans", "missing side", f"turn {turn}")
        else:
            left = build_plan(found, found.bindings[0], comparison_side="left")
            right = build_plan(found, found.secondary[0], comparison_side="right")
            if left is None or right is None:
                fail("plan_failure", "compilable comparison plans", "build_plan returned None", f"turn {turn}")
        return failures
    binding = found.primary
    if binding is None:
        fail("plan_failure", "one metric binding", "none", f"turn {turn}")
        return failures
    plan = build_plan(found, binding)
    if plan is None:
        fail("plan_failure", "compilable plan", "build_plan returned None", f"turn {turn}")
        return failures
    expected_function = "count" if found.aggregation == "count" else "max" if found.aggregation == "max" else "sum"
    if found.aggregation == "rows":
        if plan.aggregations:
            fail("aggregation_failure", "row listing", "aggregation present", f"turn {turn}")
    elif not plan.aggregations or plan.aggregations[0].function != expected_function:
        actual_function = plan.aggregations[0].function if plan.aggregations else None
        fail("aggregation_failure", expected_function, actual_function, f"turn {turn}")
    if binding.currency_column is not None and not any(item.kind == "currency" for item in found.filters):
        if found.aggregation != "count" and found.aggregation != "rows":
            grouped = {item.alias for item in plan.select}
            if "currency_code" not in grouped:
                fail(
                    "currency_failure",
                    "group by currency",
                    sorted(grouped),
                    "A multi-currency measure was planned without a currency group.",
                )
    return failures
