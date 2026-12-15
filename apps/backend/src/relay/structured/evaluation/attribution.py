"""Classify an evaluation miss by the pipeline stage that produced it."""

from __future__ import annotations

from dataclasses import dataclass


FAILURE_TYPES = (
    "intent_failure",
    "metric_failure",
    "dataset_failure",
    "temporal_failure",
    "filter_failure",
    "plan_failure",
    "validation_failure",
    "sql_failure",
    "aggregation_failure",
    "currency_failure",
    "comparison_failure",
    "synthesis_failure",
    "citation_failure",
    "context_failure",
)

_ACTIONS = {
    "intent_failure": "Compare the question cues with the expected action. Do not answer when the case expects clarification or abstention.",
    "metric_failure": "The selected business metric does not match the question. Keep operating expenses, transaction expenditure, budgets, invoices, and payments distinct.",
    "dataset_failure": "The query used a different dataset from the one that holds this metric.",
    "temporal_failure": "The date column or the period bounds do not match the question. Do not substitute a project start date or a payment date.",
    "filter_failure": "A requested filter is missing or an extra filter was applied before the aggregation.",
    "plan_failure": "The semantic query plan does not match the expected metric, filters, grouping, or aggregation.",
    "validation_failure": "A valid plan was rejected or an invalid plan was accepted.",
    "sql_failure": "The executed rows do not match the independent CSV calculation. Inspect the compiled filters and the source file before changing the expected value.",
    "aggregation_failure": "Grouping, ranking, or the aggregate function does not match the independent calculation.",
    "currency_failure": "Currencies were combined, inferred, or labeled incorrectly. Do not convert currencies in this milestone.",
    "comparison_failure": "Incompatible metrics were given a variance, or aligned amounts do not match the independent series.",
    "synthesis_failure": "The SQL result is fine, but the final answer adds, drops, or changes a number or a required limitation.",
    "citation_failure": "The answer does not attribute the dataset that supplied the figure.",
    "context_failure": "A follow-up dropped the metric, period, or filter that the previous turn established.",
}


@dataclass(frozen=True)
class AttributedFailure:
    case_id: str
    question: str
    failure_type: str
    expected: str
    actual: str
    evidence: str
    corrective_action: str

    def as_dict(self) -> dict[str, str]:
        return {
            "case_id": self.case_id,
            "question": self.question,
            "failure_type": self.failure_type,
            "expected": self.expected,
            "actual": self.actual,
            "evidence": self.evidence,
            "corrective_action": self.corrective_action,
        }


def attribute(
    case_id: str,
    question: str,
    failure_type: str,
    expected: object,
    actual: object,
    evidence: str,
) -> AttributedFailure:
    if failure_type not in FAILURE_TYPES:
        raise ValueError(f"Unknown failure type {failure_type}.")
    return AttributedFailure(
        case_id=case_id,
        question=question,
        failure_type=failure_type,
        expected=str(expected),
        actual=str(actual),
        evidence=evidence,
        corrective_action=_ACTIONS[failure_type],
    )
