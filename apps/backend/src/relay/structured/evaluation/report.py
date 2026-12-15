"""Machine-readable and human-readable R3.8 evaluation reports.

Intent, plan, numerical, and answer scores stay separate.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from relay.structured.evaluation.cases import BENCHMARK_VERSION, benchmark_cases
from relay.structured.evaluation.expectations import expected_case_ids
from relay.structured.evaluation.grade import GradeReport
from relay.structured.evaluation.plan_grade import PlanReport
from relay.structured.evaluation.execute_grade import NumericalReport


def build_report(
    intent: GradeReport,
    plans: PlanReport,
    numerical: NumericalReport | None = None,
    *,
    workspace: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "benchmark_version": BENCHMARK_VERSION,
        "question_count": len(benchmark_cases()),
        "numerical_case_count": len(expected_case_ids()),
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "workspace": workspace,
        "intent_accuracy": _metric(intent, "intent_accuracy"),
        "metric_accuracy": _metric(intent, "metric_accuracy"),
        "dataset_accuracy": _metric(intent, "dataset_accuracy"),
        "temporal_accuracy": _metric(intent, "temporal_accuracy"),
        "filter_accuracy": _metric(intent, "filter_accuracy"),
        "clarification_accuracy": _metric(intent, "clarification_accuracy"),
        "abstention_accuracy": _metric(intent, "abstention_accuracy"),
        "follow_up_continuity": _metric(intent, "follow_up_continuity"),
        "plan_correctness": {"passed": plans.passed, "failed": plans.failed, "total": plans.total},
        "categories": intent.by_category,
        "plan_failures": [item.as_dict() for item in plans.failures],
    }
    if numerical is None:
        payload["numerical_execution"] = None
        payload["final_answer"] = None
        payload["failure_attribution"] = payload["plan_failures"]
        return payload
    answer_failures = [item for item in numerical.failures if item.failure_type == "synthesis_failure"]
    number_failures = [item for item in numerical.failures if item.failure_type != "synthesis_failure"]
    payload["numerical_execution"] = {
        "evaluated": numerical.evaluated,
        "passed_turns": numerical.passed,
        "failed_cases": numerical.failed,
        "failed_turns": len(number_failures),
    }
    payload["final_answer"] = {
        "synthesis_failures": len(answer_failures),
    }
    payload["failure_attribution"] = [item.as_dict() for item in (*plans.failures, *numerical.failures)]
    payload["turns"] = numerical.case_results
    return payload


def render_report(payload: dict[str, Any]) -> str:
    lines = [
        f"Benchmark {payload['benchmark_version']}",
        f"Questions: {payload['question_count']}",
        f"Numerical cases: {payload['numerical_case_count']}",
        f"Evaluated at: {payload['evaluated_at']}",
        "",
        "Intent metrics (passed/applicable):",
    ]
    for name in (
        "intent_accuracy",
        "metric_accuracy",
        "dataset_accuracy",
        "temporal_accuracy",
        "filter_accuracy",
        "clarification_accuracy",
        "abstention_accuracy",
        "follow_up_continuity",
    ):
        metric = payload[name]
        lines.append(f"- {name}: {metric['passed']}/{metric['applicable']}")
    plan = payload["plan_correctness"]
    lines.append(f"Plan correctness: {plan['passed']}/{plan['total']} cases")
    numerical = payload.get("numerical_execution")
    if numerical:
        lines.append(
            f"Numerical turns passed: {numerical['passed_turns']}/{numerical['evaluated']}"
        )
        lines.append(f"Cases with a numerical failure: {numerical['failed_cases']}")
    failures = payload.get("failure_attribution") or []
    if failures:
        lines.append("")
        lines.append("Failures:")
        for item in failures:
            lines.append(
                f"- {item['case_id']} {item['failure_type']}: expected {item['expected']}, "
                f"actual {item['actual']}. {item['corrective_action']}"
            )
    return "\n".join(lines)


def dump_report(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, default=str)


def _metric(report: GradeReport, name: str) -> dict[str, int]:
    values = report.metrics[name]
    return {"passed": values["passed"], "applicable": values["applicable"]}
