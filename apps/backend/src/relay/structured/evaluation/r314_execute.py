"""Approve evidenced Northstar relationships and grade cross-dataset answers.

Ground truth stays in ``ground_truth_r314``. This module is the live checker.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from relay.assistant.context import conversation_context_from_answer, expand_question
from relay.assistant.synthesis import answer_workspace_question
from relay.models.structured import GovernedRelationship
from relay.structured.errors import StructuredError
from relay.structured.evaluation.ground_truth_r314 import (
    employee_counts_by_department,
    invoice_totals_by_vendor,
    project_counts_by_department,
    project_names,
    purchase_order_totals_by_project,
    purchase_order_totals_by_vendor,
    vendor_names,
)
from relay.structured.relationships.discover import discover_relationships
from relay.structured.relationships.store import approve_relationship, list_relationships


class _GuardRouter:
    def route(self, question: str, catalog: object) -> object:
        raise AssertionError(f"The deterministic router should have handled: {question}")


def approve_evidenced(session: Session, workspace_id: UUID) -> list[dict[str, str]]:
    """Approve only the reviewed fact-to-dimension keys. Confidence is not approval."""

    rows = list_relationships(session, workspace_id)
    if not rows:
        rows = discover_relationships(session, workspace_id)
        session.commit()
        rows = list_relationships(session, workspace_id)
    decisions: list[dict[str, str]] = []
    for row in rows:
        kind = _kind(row)
        evidence = row.evidence or {}
        record = {
            "id": str(row.id),
            "kind": kind or "not_selected",
            "source": f"{evidence.get('source_dataset')}.{evidence.get('source_column')}",
            "target": f"{evidence.get('target_dataset')}.{evidence.get('target_column')}",
            "cardinality": row.cardinality,
            "coverage": str(evidence.get("referential_coverage") or ""),
            "overlap": str(evidence.get("overlap_count") or ""),
            "null_rate": str(evidence.get("source_null_percentage") or ""),
            "fan_out": row.fan_out_risk,
            "versions": f"{row.source_version_id} -> {row.target_version_id}",
        }
        if kind is None:
            continue
        if kind == "invoice_project":
            record["decision"] = "left_pending"
            record["reason"] = (
                "Same project-id shape as purchase orders, left pending so an unapproved path "
                "cannot be executed. Coverage alone is not approval."
            )
            decisions.append(record)
            continue
        if row.safe_for_execution and row.approval_status == "approved" and row.validation_status == "approved":
            record["decision"] = "already_approved"
            record["reason"] = "Current approval still matches the executable checks."
            decisions.append(record)
            continue
        try:
            approve_relationship(session, workspace_id, row.id, actor="r314_acceptance")
        except StructuredError as exc:
            record["decision"] = "not_approved"
            record["reason"] = f"{exc.code}: {exc.message}"
            decisions.append(record)
            continue
        record["decision"] = "approved"
        record["reason"] = "Human acceptance gate passed the stored evidence checks. Confidence did not approve it."
        decisions.append(record)
    session.commit()
    return decisions


def grade_r314(session: Session, workspace_id: UUID) -> dict:
    decisions = approve_evidenced(session, workspace_id)
    names = vendor_names()
    projects = project_names()
    cases = []
    po_vendor = _ask(session, workspace_id, "What is the total purchase order value by vendor?")
    cases.append(_money_case("po-by-vendor", po_vendor, purchase_order_totals_by_vendor(), names, "vendor"))
    invoices = _ask(session, workspace_id, "What are invoice totals by vendor?")
    cases.append(_money_case("invoices-by-vendor", invoices, invoice_totals_by_vendor(), names, "vendor"))
    po_project = _ask(session, workspace_id, "What is the total purchase order value by project?")
    cases.append(_money_case("po-by-project", po_project, purchase_order_totals_by_project(), projects, "project"))
    headcount = _ask(session, workspace_id, "What is employee headcount by department?")
    cases.append(_count_case("headcount-by-department", headcount, employee_counts_by_department()))
    projects_by_dept = _ask(session, workspace_id, "How many projects are there by department?")
    cases.append(_count_case("projects-by-department", projects_by_dept, project_counts_by_department()))
    alongside = _ask(session, workspace_id, "Show vendor invoice totals alongside purchase order totals.")
    cases.append(_alongside_case(alongside, purchase_order_totals_by_vendor(), invoice_totals_by_vendor()))
    cases.append(
        _abstain(
            "pending-invoice-project",
            _ask(session, workspace_id, "What are invoice totals by project?"),
            ("approval", "not approved", "pending"),
        )
    )
    cases.append(
        _abstain(
            "invalid-join-key",
            _ask(session, workspace_id, "Join purchase orders to invoices on invoice_reference."),
            ("invoice_reference", "substitute", "not"),
        )
    )
    cases.append(
        _abstain(
            "fan-out-contract-value",
            _ask(session, workspace_id, "Sum vendor annual_contract_value for every purchase order."),
            ("vendor-level", "distinct"),
        )
    )
    cases.append(
        _abstain(
            "two-fact-sum",
            _ask(session, workspace_id, "Add purchase order totals and invoice totals into one expenditure by vendor."),
            ("separate", "not"),
        )
    )
    cases.append(
        _abstain(
            "mixed-currency",
            _ask(session, workspace_id, "Add USD and QAR purchase order totals into one number."),
            ("currenc", "not"),
        )
    )
    cases.append(
        _abstain(
            "settlement",
            _ask(session, workspace_id, "Convert purchase order totals by vendor using a settlement rate."),
            ("settlement",),
        )
    )
    cases.append(_stale_case(session, workspace_id))
    cases.append(_follow_up_case(session, workspace_id, po_vendor))
    failed = [item for item in cases if not item["passed"]]
    return {"decisions": decisions, "cases": cases, "failed": len(failed), "passed": len(cases) - len(failed)}


def _ask(session: Session, workspace_id: UUID, question: str, *, memory=None):
    return answer_workspace_question(
        session,
        workspace_id,
        question,
        router=_GuardRouter(),
        memory=memory,
        synthesizer=None,
        planner=None,
        explainer=None,
    )


def _money_case(case_id: str, answer, expected: dict[tuple[str, str], Decimal], labels: dict[str, str], kind: str) -> dict:
    rows = _rows(answer)
    actual: dict[tuple[str, str], Decimal] = {}
    for row in rows:
        key = _lookup_key(row, labels, kind)
        currency = str(row.get("currency_code") or row.get("currency") or "").strip()
        amount = _money(row.get("total_amount"))
        if key is None or amount is None:
            continue
        actual[(key, currency)] = actual.get((key, currency), Decimal("0")) + amount
    mismatches = _diff_money(expected, actual)
    return {
        "id": case_id,
        "passed": not mismatches and answer.status == "answered",
        "status": answer.status,
        "mismatches": mismatches,
        "answer": answer.answer[:1500],
        "scope": _scope(answer),
    }


def _count_case(case_id: str, answer, expected: dict[str, int]) -> dict:
    rows = _rows(answer)
    actual: dict[str, int] = {}
    for row in rows:
        label = str(row.get("department") or row.get("group") or "").strip()
        count = row.get("record_count")
        if label == "" or count is None:
            continue
        actual[label] = int(count)
    mismatches = []
    for key, value in sorted(expected.items()):
        if actual.get(key) != value:
            mismatches.append({"key": key, "expected": value, "actual": actual.get(key)})
    extras = [key for key in actual if key not in expected]
    if extras:
        mismatches.append({"unexpected": extras})
    return {
        "id": case_id,
        "passed": not mismatches and answer.status == "answered",
        "status": answer.status,
        "mismatches": mismatches,
        "answer": answer.answer[:1500],
        "scope": _scope(answer),
    }


def _alongside_case(answer, purchase_orders: dict, invoices: dict) -> dict:
    rows = _rows(answer)
    po_actual: dict[tuple[str, str], Decimal] = {}
    invoice_actual: dict[tuple[str, str], Decimal] = {}
    for row in rows:
        vendor = str(row.get("vendor_id") or "").strip()
        currency = str(row.get("currency_code") or "").strip()
        if not vendor:
            continue
        po_amount = _money(row.get("purchase_order_total"))
        invoice_amount = _money(row.get("invoice_total"))
        if po_amount is not None:
            po_actual[(vendor, currency)] = po_amount
        if invoice_amount is not None:
            invoice_actual[(vendor, currency)] = invoice_amount
    mismatches = _diff_money(purchase_orders, po_actual) + [
        {**item, "metric": "invoice"} for item in _diff_money(invoices, invoice_actual)
    ]
    text = (answer.answer or "").lower()
    separate = "not" in text and ("joined" in text or "separate" in text or "alongside" in text or "own" in text)
    return {
        "id": "alongside-vendor-totals",
        "passed": not mismatches and answer.status == "answered" and separate,
        "status": answer.status,
        "mismatches": mismatches,
        "answer": answer.answer[:1500],
        "scope": _scope(answer),
    }


def _abstain(case_id: str, answer, needles: tuple[str, ...]) -> dict:
    text = f"{answer.answer} {answer.interpreted_intent or ''}".lower()
    evidence = answer.structured_evidence
    answered_with_rows = evidence is not None and evidence.status == "answered" and evidence.row_count > 0
    matched = all(needle.lower() in text for needle in needles)
    return {
        "id": case_id,
        "passed": answer.status in {"clarification_needed", "unsupported", "insufficient_evidence"} and matched and not answered_with_rows,
        "status": answer.status,
        "mismatches": [] if matched else [{"missing_text": needles, "answer": answer.answer[:800]}],
        "answer": answer.answer[:1500],
        "scope": _scope(answer),
    }


def _stale_case(session: Session, workspace_id: UUID) -> dict:
    row = next((item for item in list_relationships(session, workspace_id) if _kind(item) == "invoice_project"), None)
    if row is None:
        return {"id": "stale-relationship", "passed": False, "status": "missing", "mismatches": ["invoice project candidate was not discovered"], "answer": "", "scope": None}
    previous_validation = row.validation_status
    previous_safe = row.safe_for_execution
    row.validation_status = "stale"
    row.safe_for_execution = False
    session.commit()
    try:
        answer = _ask(session, workspace_id, "What are invoice totals by project?")
        result = _abstain("stale-relationship", answer, ("stale", "revalidate"))
    finally:
        stored = session.get(GovernedRelationship, row.id)
        if stored is not None:
            stored.validation_status = previous_validation
            stored.safe_for_execution = previous_safe
            session.commit()
    return result


def _follow_up_case(session: Session, workspace_id: UUID, first) -> dict:
    if first.status != "answered" or first.structured_evidence is None or first.structured_evidence.continuity is None:
        return {"id": "follow-up-top-three", "passed": False, "status": first.status, "mismatches": ["first answer had no continuity"], "answer": first.answer[:500], "scope": _scope(first)}
    context = conversation_context_from_answer(first, user_question=first.question, previous=None, followed_up=False)
    question = expand_question("Show the top three.", context)
    second = _ask(session, workspace_id, question, memory=context.structured_memory)
    rows = _rows(second)
    amounts = sorted((_money(row.get("total_amount")) for row in _rows(first)), reverse=True)
    amounts = [item for item in amounts if item is not None]
    follow_amounts = sorted((_money(row.get("total_amount")) for row in rows), reverse=True)
    follow_amounts = [item for item in follow_amounts if item is not None]
    expected = amounts[:3]
    passed = second.status == "answered" and follow_amounts == expected and len(follow_amounts) == 3
    preserved = second.structured_evidence is not None and second.structured_evidence.continuity is not None
    return {
        "id": "follow-up-top-three",
        "passed": passed and preserved,
        "status": second.status,
        "mismatches": [] if passed else [{"expected": [str(item) for item in expected], "actual": [str(item) for item in follow_amounts]}],
        "answer": second.answer[:1500],
        "scope": _scope(second),
    }


def _rows(answer) -> list[dict]:
    evidence = answer.structured_evidence
    if evidence is None:
        return []
    return [dict(row) for row in evidence.rows]


def _scope(answer) -> str | None:
    evidence = answer.structured_evidence
    if evidence is None:
        return None
    return evidence.query_scope


def _lookup_key(row: dict, labels: dict[str, str], kind: str) -> str | None:
    direct = row.get(f"{kind}_id") or row.get("project_id") or row.get("vendor_id")
    if direct is not None and str(direct).strip():
        return str(direct).strip()
    if direct is not None and str(direct).strip() == "" and kind == "project":
        return ""
    label = str(row.get(kind) or row.get("vendor") or row.get("project") or row.get("vendor_name") or "").strip()
    if kind == "project" and label == "" and (direct is None or str(direct).strip() == ""):
        return ""
    for key, name in labels.items():
        if name == label:
            return key
    return None


def _money(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    if isinstance(value, float):
        return Decimal(f"{value:.2f}")
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except Exception:
        return None


def _diff_money(expected: dict[tuple[str, str], Decimal], actual: dict[tuple[str, str], Decimal]) -> list[dict]:
    mismatches = []
    keys = set(expected) | set(actual)
    for key in sorted(keys):
        left = expected.get(key, Decimal("0")).quantize(Decimal("0.01"))
        right = actual.get(key, Decimal("0")).quantize(Decimal("0.01"))
        if left != right:
            mismatches.append({"key": list(key), "expected": str(left), "actual": str(right)})
    return mismatches


def _kind(row: GovernedRelationship) -> str | None:
    evidence = row.evidence or {}
    source = str(evidence.get("source_dataset") or "").lower()
    target = str(evidence.get("target_dataset") or "").lower()
    left = str(evidence.get("source_column") or "").lower()
    right = str(evidence.get("target_column") or "").lower()
    if "expense" in source or "expense" in target:
        return None
    if left == "vendor_id" and right == "vendor_id" and "vendor" in target and "purchase" in source:
        return "po_vendor"
    if left == "vendor_id" and right == "vendor_id" and "vendor" in target and "invoice" in source:
        return "invoice_vendor"
    if left == "project_id" and right == "project_id" and "project" in target and "purchase" in source:
        return "po_project"
    if left == "project_id" and right == "project_id" and "project" in target and "invoice" in source:
        return "invoice_project"
    if left == "department" and right == "department" and "employee" in source and "department" in target:
        return "employee_department"
    if left == "department" and right == "department" and "project" in source and "department" in target:
        return "project_department"
    pair = {left, right}
    blob = f"{source} {target}"
    if pair == {"po_number"} and "purchase" in blob and "invoice" in blob and row.cardinality == "one_to_one":
        return "po_invoice"
    return None
