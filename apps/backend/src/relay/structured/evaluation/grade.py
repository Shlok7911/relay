"""Deterministic grader for the business-question benchmark.

Intent checks use understand_question. They do not execute SQL and they do not
ask a model to judge the answer. Numeric checks belong to ground_truth.py and
the comparison tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from relay.structured.evaluation.cases import BenchmarkCase, Check, benchmark_cases
from relay.structured.evaluation.fixture import northstar_schema
from relay.structured.query.catalog import WorkspaceCatalog
from relay.structured.query.intelligence import (
    QuestionUnderstanding,
    memory_from_understanding,
    understand_question,
)

_TODAY = date(2026, 12, 14)


@dataclass
class Failure:
    case_id: str
    category: str
    question: str
    check: str
    expected: str
    actual: str


@dataclass
class GradeReport:
    total: int
    passed: int
    failed: int
    by_category: dict[str, dict[str, int]]
    metrics: dict[str, dict[str, int]]
    failures: list[Failure] = field(default_factory=list)

    @property
    def repeatable_key(self) -> tuple:
        return (
            self.total,
            self.passed,
            self.failed,
            tuple(sorted(self.by_category.items())),
            tuple((name, values["passed"], values["applicable"]) for name, values in sorted(self.metrics.items())),
            tuple((item.case_id, item.check, item.expected, item.actual) for item in self.failures),
        )


def grade_benchmark(
    catalog: WorkspaceCatalog | None = None,
    *,
    today: date = _TODAY,
) -> GradeReport:
    active = catalog or northstar_schema()
    failures: list[Failure] = []
    metric_counts: dict[str, dict[str, int]] = {
        name: {"passed": 0, "applicable": 0}
        for name in (
            "intent_accuracy",
            "metric_accuracy",
            "dataset_accuracy",
            "temporal_accuracy",
            "filter_accuracy",
            "clarification_accuracy",
            "abstention_accuracy",
            "follow_up_continuity",
        )
    }
    categories: dict[str, dict[str, int]] = {}
    cases = benchmark_cases()
    for case in cases:
        categories.setdefault(case.category, {"passed": 0, "failed": 0, "total": 0})
        categories[case.category]["total"] += 1
        found = understand_question(case.question, active, today=today)
        case_failures = _check(case, case.question, found, metric_counts)
        memory = memory_from_understanding(found)
        for follow in case.follow_ups:
            if memory is None:
                case_failures.append(
                    Failure(case.id, case.category, follow.question, "follow_up_continuity", "preserved context", "no memory")
                )
                _count(metric_counts, "follow_up_continuity", False)
                continue
            followed = understand_question(
                f"{case.question}\nFollow-up: {follow.question}",
                active,
                today=today,
                memory=memory,
            )
            follow_failures = _check(case, follow.question, followed, metric_counts, expect=follow.expect)
            _count(metric_counts, "follow_up_continuity", not follow_failures)
            case_failures.extend(follow_failures)
            memory = memory_from_understanding(followed) or memory
        if case_failures:
            categories[case.category]["failed"] += 1
            failures.extend(case_failures)
        else:
            categories[case.category]["passed"] += 1
    return GradeReport(
        total=len(cases),
        passed=sum(item["passed"] for item in categories.values()),
        failed=sum(item["failed"] for item in categories.values()),
        by_category=categories,
        metrics=metric_counts,
        failures=failures,
    )


def render_report(report: GradeReport) -> str:
    lines = [
        f"Questions: {report.total}",
        f"Passed: {report.passed}",
        f"Failed: {report.failed}",
        "",
        "Metrics (passed/applicable):",
    ]
    for name, values in report.metrics.items():
        lines.append(f"- {name}: {values['passed']}/{values['applicable']}")
    lines.append("")
    lines.append("Categories:")
    for category, values in sorted(report.by_category.items()):
        lines.append(
            f"- {category}: {values['passed']} passed, {values['failed']} failed, {values['total']} total"
        )
    if report.failures:
        lines.append("")
        lines.append("Failures:")
        for failure in report.failures:
            lines.append(
                f"- {failure.case_id} {failure.check}: expected {failure.expected}, actual {failure.actual} ({failure.question})"
            )
    return "\n".join(lines)


def _check(
    case: BenchmarkCase,
    question: str,
    found: QuestionUnderstanding,
    metrics: dict[str, dict[str, int]],
    *,
    expect: Check | None = None,
) -> list[Failure]:
    target = expect or case.expect
    failures: list[Failure] = []

    def fail(check: str, expected: object, actual: object) -> None:
        failures.append(Failure(case.id, case.category, question, check, str(expected), str(actual)))

    intent_ok = found.action == target.action
    _count(metrics, "intent_accuracy", intent_ok)
    if not intent_ok:
        fail("intent_accuracy", target.action, found.action)
    if target.metric_id is not None or target.action == "answer":
        metric_ok = found.metric_id == target.metric_id
        _count(metrics, "metric_accuracy", metric_ok)
        if not metric_ok:
            fail("metric_accuracy", target.metric_id, found.metric_id)
    if target.dataset is not None:
        actual_dataset = found.primary.table.dataset_name if found.primary is not None else None
        dataset_ok = actual_dataset == target.dataset
        _count(metrics, "dataset_accuracy", dataset_ok)
        if not dataset_ok:
            fail("dataset_accuracy", target.dataset, actual_dataset)
    if target.grain is not None or target.period_label is not None or target.date_dimension is not None:
        actual_dimension = None
        if found.primary is not None and found.primary.date_column is not None:
            actual_dimension = found.primary.date_column.source_name
        elif found.primary is not None and found.primary.period_year is not None:
            actual_dimension = found.primary.period_year.source_name
        temporal_ok = True
        if target.grain is not None and found.grain != target.grain:
            temporal_ok = False
        if target.period_label is not None and found.period_label != target.period_label:
            temporal_ok = False
        if target.date_dimension is not None and actual_dimension != target.date_dimension:
            temporal_ok = False
        _count(metrics, "temporal_accuracy", temporal_ok)
        if not temporal_ok:
            fail(
                "temporal_accuracy",
                f"grain={target.grain} period={target.period_label} date={target.date_dimension}",
                f"grain={found.grain} period={found.period_label} date={actual_dimension}",
            )
    if target.filter_kind is not None:
        matched = any(item.kind == target.filter_kind and item.value == target.filter_value for item in found.filters)
        _count(metrics, "filter_accuracy", matched)
        if not matched:
            actual_filters = tuple((item.kind, item.value) for item in found.filters)
            fail("filter_accuracy", (target.filter_kind, target.filter_value), actual_filters)
    if target.action == "clarify":
        _count(metrics, "clarification_accuracy", found.action == "clarify")
    if target.action == "unsupported":
        _count(metrics, "abstention_accuracy", found.action == "unsupported")
    if target.comparison is not None and found.comparison != target.comparison:
        fail("comparison", target.comparison, found.comparison)
    if target.budget_stem is not None and found.budget_stem != target.budget_stem:
        fail("budget_stem", target.budget_stem, found.budget_stem)
    if target.group is not None and tuple(found.group_by) != target.group:
        fail("group", target.group, found.group_by)
    return failures


def _count(metrics: dict[str, dict[str, int]], name: str, passed: bool) -> None:
    metrics[name]["applicable"] += 1
    if passed:
        metrics[name]["passed"] += 1
