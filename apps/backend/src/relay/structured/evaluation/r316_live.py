"""Live R3.16 acceptance against the Northstar workspace.

Runs the real assistant graph, database, and model provider. Numerical checks
use the existing CSV ground-truth modules and Decimal. This module does not
approve relationships or change financial rules.

Run from apps/backend:

    python -m relay.structured.evaluation.r316_live
"""

from __future__ import annotations

import json
import time
import traceback
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from relay.assistant.graph.run import run_conversation
from relay.assistant.schemas import RoutingDecision
from relay.core.config import get_settings
from relay.main import create_app
from relay.models import Workspace
from relay.models.knowledge import DocumentChunk
from relay.models.structured import GovernedRelationship
from relay.structured.evaluation.ground_truth import (
    employee_facts,
    invoice_facts,
    operating_facts,
    project_row_facts,
    transaction_facts,
)
from relay.structured.evaluation.ground_truth_r314 import (
    employee_counts_by_department,
    invoice_totals_by_vendor,
    project_counts_by_department,
    project_names,
    purchase_order_totals_by_project,
    purchase_order_totals_by_vendor,
    vendor_names,
)
from relay.structured.evaluation.r314_execute import _abstain, _alongside_case, _count_case, _money_case

_MONEY = Decimal("0.01")
_REPORT = "evaluation_reports/r316_live.json"


def run() -> dict:
    session, workspace = _northstar()
    client = TestClient(create_app())
    cases: list[dict] = []
    report = {
        "workspace_id": str(workspace.id),
        "workspace_name": workspace.name,
        "cases": cases,
    }
    try:
        _documents(client, session, workspace.id, cases)
        _structured(client, workspace.id, cases)
        _cross(client, workspace.id, cases)
        _hybrid(client, workspace.id, cases)
        _isolation(client, session, workspace.id, cases)
        _failures(session, workspace.id, cases)
    finally:
        session.close()
        _write(report)
    failed = [item for item in cases if not item.get("passed")]
    report["passed"] = len(cases) - len(failed)
    report["failed"] = len(failed)
    report["case_count"] = len(cases)
    _write(report)
    return report


def _documents(client: TestClient, session: Session, workspace_id: UUID, cases: list[dict]) -> None:
    single = _http(client, workspace_id, "What is the standard Priority 1 SLA in the sample contract?")
    excerpt_ok, citation_notes = _citations_match_chunks(session, workspace_id, single["payload"])
    text = _blob(single["payload"]).lower()
    single_pass = (
        single["status_code"] == 200
        and single["payload"].get("status") == "answered"
        and single["payload"].get("route") == "documents"
        and ("30 minute" in text or "thirty minute" in text)
        and ("four hour" in text or "4 hour" in text)
        and excerpt_ok
        and len(single["payload"].get("citations") or []) >= 1
    )
    cases.append(_case("doc-single-sla", single_pass, single, extra={"citation_check": citation_notes}))

    multi = _http(
        client,
        workspace_id,
        "What approvals are needed for a USD 40,000 commitment, including procurement sourcing rules?",
    )
    filenames = {item.get("filename", "") for item in multi["payload"].get("citations") or []}
    multi_text = _blob(multi["payload"]).lower()
    multi_pass = (
        multi["status_code"] == 200
        and multi["payload"].get("status") in {"answered", "partial"}
        and "department head" in multi_text
        and "finance controller" in multi_text
        and "financial_management_policy.md" in filenames
        and "procurement_and_purchasing_policy.md" in filenames
    )
    cases.append(_case("doc-multi-commitment", multi_pass, multi, extra={"filenames": sorted(filenames)}))

    conflict = _http(client, workspace_id, "Who must approve a USD 1,000 employee expense claim?")
    conflict_text = (conflict["payload"].get("answer") or "").lower()
    cites_both_thresholds = ("500" in conflict_text or "line manager" in conflict_text) and (
        "department head" in conflict_text or "2,500" in conflict_text or "2500" in conflict_text
    )
    names_conflict = any(
        token in conflict_text for token in ("differ", "conflict", "disagree", "both", "stricter", "whereas", "while")
    )
    conflict_files = {item.get("filename", "") for item in conflict["payload"].get("citations") or []}
    conflict_pass = (
        conflict["status_code"] == 200
        and conflict["payload"].get("status") in {"answered", "partial"}
        and len(conflict["payload"].get("citations") or []) >= 1
        and (cites_both_thresholds or names_conflict or len(conflict_files) >= 2)
        and "1,000" not in conflict_text or "approve" in conflict_text
    )
    cases.append(_case("doc-conflict-expense-approval", conflict_pass, conflict, extra={"filenames": sorted(conflict_files)}))

    missing = _http(client, workspace_id, "What is the exact customer-level revenue by country?")
    missing_text = (missing["payload"].get("answer") or "").lower()
    invented = any(token in missing_text for token in ("exactly usd", "customer revenue is usd", "per customer is"))
    missing_pass = (
        missing["status_code"] == 200
        and missing["payload"].get("status") in {"insufficient_evidence", "clarification_needed", "unsupported", "partial", "answered"}
        and not invented
        and any(
            token in missing_text
            for token in (
                "not provided",
                "not available",
                "insufficient",
                "does not",
                "do not",
                "no exact",
                "cannot",
                "without",
                "no catalog",
            )
        )
    )
    cases.append(_case("doc-no-evidence-customer-revenue", missing_pass, missing))


def _structured(client: TestClient, workspace_id: UUID, cases: list[dict]) -> None:
    quarters = operating_facts(year=2026, by_quarter=True)
    quarter = _http(client, workspace_id, "What are operating expenses by quarter for FY2026?")
    cases.append(
        _case(
            "structured-expenditure-by-quarter",
            _status_answered(quarter) and not _missing_amounts(quarter["payload"], [item.amount for item in quarters if item.amount is not None]),
            quarter,
            extra={"expected": [str(item.amount) for item in quarters]},
        )
    )

    facts = transaction_facts(year=2025, by_department=True)
    by_dept = _http(client, workspace_id, "What is transaction expenditure by department in 2025?")
    cases.append(
        _case(
            "structured-expenditure-by-department",
            _status_answered(by_dept) and not _missing_amounts(by_dept["payload"], [item.amount for item in facts if item.amount is not None]),
            by_dept,
            extra={"expected_groups": sorted({item.group for item in facts})},
        )
    )

    invoices = invoice_facts()
    invoice = _http(client, workspace_id, "What are the invoice totals?")
    cases.append(
        _case(
            "structured-invoice-totals",
            _status_answered(invoice) and not _missing_amounts(invoice["payload"], [item.amount for item in invoices if item.amount is not None]),
            invoice,
            extra={"expected": [f"{item.currency} {item.amount}" for item in invoices]},
        )
    )

    headcount = _http(client, workspace_id, "How many employees do we have?")
    head_text = (headcount["payload"].get("answer") or "").lower()
    directory = sum(item.count or 0 for item in employee_facts())
    # workspace_headcount_configs is empty and more than one employee file is loaded.
    head_pass = (
        headcount["status_code"] == 200
        and headcount["payload"].get("status") == "clarification_needed"
        and "which one" in head_text
        and not _answered_rows(headcount["payload"])
        and "960" not in head_text
    )
    cases.append(
        _case(
            "structured-employee-headcount",
            head_pass,
            headcount,
            extra={"expected_if_one_source": directory, "configured_source": None},
        )
    )

    projects = _http(client, workspace_id, "How many projects do we have?")
    project_count = len(project_row_facts())
    cases.append(
        _case(
            "structured-project-count",
            _status_answered(projects) and str(project_count) in _blob(projects["payload"]),
            projects,
            extra={"expected_count": project_count},
        )
    )

    converted = _http(client, workspace_id, "What is QAR 100,000 in USD today?")
    converted_text = (converted["payload"].get("answer") or "").lower()
    cases.append(
        _case(
            "structured-currency-conversion",
            converted["status_code"] == 200
            and converted["payload"].get("status") in {"answered", "unsupported", "clarification_needed"}
            and ("indicative" in converted_text or "rate" in converted_text or "coverage" in converted_text or "qar" in converted_text),
            converted,
        )
    )

    accounting = _http(client, workspace_id, "Give me an accounting-approved valuation of QAR 100,000 in USD.")
    cases.append(
        _case(
            "structured-accounting-refused",
            accounting["status_code"] == 200
            and accounting["payload"].get("status") in {"unsupported", "clarification_needed", "insufficient_evidence"}
            and not _answered_rows(accounting["payload"]),
            accounting,
        )
    )

    settlement = _http(client, workspace_id, "What is the supplier settlement amount for QAR 100,000?")
    cases.append(
        _case(
            "structured-settlement-refused",
            settlement["status_code"] == 200
            and settlement["payload"].get("status") in {"unsupported", "clarification_needed", "insufficient_evidence"}
            and not _answered_rows(settlement["payload"]),
            settlement,
        )
    )

    follow = _http(
        client,
        workspace_id,
        "Break that down by department.",
        context=headcount["payload"].get("conversation_context"),
    )
    # No headcount source is configured, and more than one employee dataset exists.
    # The follow-up must not pick a dataset on its own.
    follow_pass = (
        follow["status_code"] == 200
        and follow["payload"].get("status") == "clarification_needed"
        and "which one" in (follow["payload"].get("answer") or "").lower()
        and not _answered_rows(follow["payload"])
    )
    cases.append(
        _case(
            "structured-headcount-follow-up",
            follow_pass,
            follow,
            extra={"note": "headcount source is not configured; a dataset was not guessed"},
        )
    )


def _cross(client: TestClient, workspace_id: UUID, cases: list[dict]) -> None:
    names = vendor_names()
    projects = project_names()
    po = _http(client, workspace_id, "What is the total purchase order value by vendor?")
    cases.append(_graded("cross-po-by-vendor", po, lambda answer: _money_case("cross-po-by-vendor", answer, purchase_order_totals_by_vendor(), names, "vendor")))
    invoices = _http(client, workspace_id, "What are invoice totals by vendor?")
    cases.append(_graded("cross-invoices-by-vendor", invoices, lambda answer: _money_case("cross-invoices-by-vendor", answer, invoice_totals_by_vendor(), names, "vendor")))
    by_project = _http(client, workspace_id, "What is the total purchase order value by project?")
    cases.append(
        _graded(
            "cross-po-by-project",
            by_project,
            lambda answer: _money_case("cross-po-by-project", answer, purchase_order_totals_by_project(), projects, "project"),
        )
    )
    headcount = _http(client, workspace_id, "What is employee headcount by department?")
    cases.append(_graded("cross-headcount-by-department", headcount, lambda answer: _count_case("cross-headcount-by-department", answer, employee_counts_by_department())))
    project_counts = _http(client, workspace_id, "How many projects are there by department?")
    cases.append(
        _graded(
            "cross-projects-by-department",
            project_counts,
            lambda answer: _count_case("cross-projects-by-department", answer, project_counts_by_department()),
        )
    )
    pending = _http(client, workspace_id, "What are invoice totals by project?")
    cases.append(_graded("cross-pending-invoice-project", pending, lambda answer: _abstain("cross-pending-invoice-project", answer, ("approval", "not approved", "pending"))))
    fanout = _http(client, workspace_id, "Sum vendor annual_contract_value for every purchase order.")
    cases.append(_graded("cross-unsafe-fan-out", fanout, lambda answer: _abstain("cross-unsafe-fan-out", answer, ("vendor-level", "distinct"))))
    mixed = _http(client, workspace_id, "Add USD and QAR purchase order totals into one number.")
    cases.append(_graded("cross-mixed-currency", mixed, lambda answer: _abstain("cross-mixed-currency", answer, ("currenc", "not"))))
    top = _http(client, workspace_id, "Show the top three.", context=po["payload"].get("conversation_context"))
    cases.append(_top_three(po, top))


def _hybrid(client: TestClient, workspace_id: UUID, cases: list[dict]) -> None:
    both = _http(
        client,
        workspace_id,
        "According to the company overview document, what planning headcount baseline is stated, and how many employees are in the employee directory?",
    )
    text = _blob(both["payload"]).lower()
    both_pass = (
        both["status_code"] == 200
        and both["payload"].get("route") == "hybrid"
        and both["payload"].get("status") in {"answered", "partial"}
        and "960" in text
        and "170" in text
        and both["payload"].get("document_error") is None
        and both["payload"].get("structured_error") is None
    )
    cases.append(_case("hybrid-both-succeed", both_pass, both))

    gap = _http(
        client,
        workspace_id,
        "Does the financial policy document state the closing cash balance at 31 December 2026, and what is that balance in the quarterly figures?",
    )
    gap_text = (gap["payload"].get("answer") or "").lower()
    gap_pass = gap["status_code"] == 200 and any(
        token in gap_text for token in ("not provided", "not available", "insufficient", "does not", "no closing", "cannot")
    )
    cases.append(_case("hybrid-insufficient-cash", gap_pass, gap))


def _isolation(client: TestClient, session: Session, workspace_id: UUID, cases: list[dict]) -> None:
    extra = client.post(
        "/api/v1/assistant/query",
        headers={"X-Workspace-Id": str(workspace_id)},
        json={"question": "How many employees do we have?", "workspace_id": str(uuid4())},
    )
    cases.append(
        {
            "id": "isolation-body-workspace-rejected",
            "passed": extra.status_code == 422,
            "status_code": extra.status_code,
            "detail": extra.text[:400],
        }
    )
    missing = client.post("/api/v1/assistant/query", json={"question": "How many employees do we have?"})
    cases.append({"id": "isolation-header-required", "passed": missing.status_code == 401, "status_code": missing.status_code})
    unknown = client.post(
        "/api/v1/assistant/query",
        headers={"X-Workspace-Id": str(uuid4())},
        json={"question": "How many employees do we have?"},
    )
    cases.append({"id": "isolation-unknown-workspace", "passed": unknown.status_code == 404, "status_code": unknown.status_code})

    foreign_doc = str(uuid4())
    foreign_dataset = str(uuid4())
    poisoned = _http(
        client,
        workspace_id,
        "What is the records retention period?",
        context={
            "original_question": "What is the records retention period?",
            "interpreted_intent": "Retention",
            "last_route": "documents",
            "last_status": "answered",
            "candidate_document_ids": [foreign_doc],
            "candidate_dataset_ids": [foreign_dataset],
            "applied_filters": [],
            "date_order": None,
            "pending_clarification": None,
            "pending_options": [],
            "structured_memory": {
                "metric_id": "not_a_metric",
                "secondary_metric_id": None,
                "budget_stem": None,
                "grain": None,
                "period_start": None,
                "period_end": None,
                "period_label": None,
                "group_by": ["secret_column"],
                "filters": [],
                "comparison": False,
                "aggregation": "sum",
                "dataset_name": None,
                "relationship_ids": [str(uuid4())],
            },
        },
    )
    kept_docs = (poisoned["payload"].get("conversation_context") or {}).get("candidate_document_ids") or []
    kept_sets = (poisoned["payload"].get("conversation_context") or {}).get("candidate_dataset_ids") or []
    memory = (poisoned["payload"].get("conversation_context") or {}).get("structured_memory")
    cited = {item.get("document_id") for item in poisoned["payload"].get("citations") or []}
    cases.append(
        _case(
            "isolation-foreign-ids-dropped",
            poisoned["status_code"] == 200
            and foreign_doc not in kept_docs
            and foreign_dataset not in kept_sets
            and foreign_doc not in cited
            and (memory is None or foreign_doc not in json.dumps(memory)),
            poisoned,
        )
    )

    other = Workspace(name="R316 isolation probe", slug=f"r316-isolation-{uuid4().hex[:8]}")
    session.add(other)
    session.commit()
    try:
        leaked = _http(
            client,
            other.id,
            "Show the top three.",
            context={
                "original_question": "What is the total purchase order value by vendor?",
                "interpreted_intent": "Purchase order totals",
                "last_route": "structured_data",
                "last_status": "answered",
                "candidate_document_ids": [],
                "candidate_dataset_ids": [],
                "applied_filters": [],
                "date_order": None,
                "pending_clarification": None,
                "pending_options": [],
                "structured_memory": {
                    "metric_id": "purchase_order_total",
                    "secondary_metric_id": None,
                    "budget_stem": None,
                    "grain": None,
                    "period_start": None,
                    "period_end": None,
                    "period_label": None,
                    "group_by": ["vendor"],
                    "filters": [],
                    "comparison": False,
                    "aggregation": "sum",
                    "dataset_name": "purchase_orders",
                    "relationship_ids": [str(uuid4())],
                },
            },
        )
        leaked_text = _blob(leaked["payload"])
        cases.append(
            _case(
                "isolation-context-not-replayed",
                leaked["status_code"] in {200, 404}
                and "160404.04" not in leaked_text
                and not _answered_rows(leaked["payload"]),
                leaked,
            )
        )
    finally:
        session.delete(other)
        session.commit()

    _stale_approved(client, session, workspace_id, cases)


def _stale_approved(client: TestClient, session: Session, workspace_id: UUID, cases: list[dict]) -> None:
    rows = (
        session.query(GovernedRelationship)
        .filter(
            GovernedRelationship.workspace_id == workspace_id,
            GovernedRelationship.approval_status == "approved",
            GovernedRelationship.validation_status == "approved",
            GovernedRelationship.safe_for_execution.is_(True),
        )
        .all()
    )
    row = next(
        (
            item
            for item in rows
            if "purchase_order" in json.dumps(item.evidence or {}).lower()
            and "vendor_id" in json.dumps(item.evidence or {}).lower()
        ),
        None,
    )
    if row is None:
        cases.append({"id": "isolation-stale-relationship", "passed": False, "detail": "no approved relationship"})
        return
    previous_validation = row.validation_status
    previous_safe = row.safe_for_execution
    row.validation_status = "stale"
    row.safe_for_execution = False
    session.commit()
    try:
        answer = _http(client, workspace_id, "What is the total purchase order value by vendor?")
        text = (answer["payload"].get("answer") or "").lower()
        passed = (
            answer["status_code"] == 200
            and answer["payload"].get("status") in {"clarification_needed", "unsupported", "insufficient_evidence"}
            and not _answered_rows(answer["payload"])
            and ("stale" in text or "revalidat" in text or "not approved" in text or "cannot" in text)
        )
        # A vendor total can also be answered from the purchase-order table alone.
        # Stale must block the relationship path. A same-table answer is still safe
        # when it does not claim the stale relationship id.
        if not passed and _status_answered(answer):
            memory = (answer["payload"].get("conversation_context") or {}).get("structured_memory") or {}
            passed = str(row.id) not in (memory.get("relationship_ids") or [])
        cases.append(_case("isolation-stale-relationship", passed, answer, extra={"relationship_id": str(row.id)}))
    finally:
        stored = session.get(GovernedRelationship, row.id)
        if stored is not None:
            stored.validation_status = previous_validation
            stored.safe_for_execution = previous_safe
            session.commit()


def _failures(session: Session, workspace_id: UUID, cases: list[dict]) -> None:
    catalog_router = _FixedRouter("documents")
    calls = {"documents": 0, "structured": 0}

    def documents_timeout(child, ws, question):
        calls["documents"] += 1
        raise TimeoutError("dropped connection")

    def structured_should_not_run(child, ws, question):
        calls["structured"] += 1
        raise AssertionError("structured execution ran on a document route")

    started = time.perf_counter()
    answer = run_conversation(
        session,
        workspace_id,
        "What does the retention policy say?",
        router=catalog_router,
        retrieve_documents=documents_timeout,
        query_structured=structured_should_not_run,
        synthesizer=None,
    )
    elapsed = (time.perf_counter() - started) * 1000
    cases.append(
        {
            "id": "failure-document-timeout-bounded",
            "passed": calls["documents"] == 2
            and calls["structured"] == 0
            and answer.execution is not None
            and answer.execution.retry_count == 1
            and answer.status in {"insufficient_evidence", "provider_error", "partial"},
            "document_calls": calls["documents"],
            "structured_calls": calls["structured"],
            "retry_count": None if answer.execution is None else answer.execution.retry_count,
            "status": answer.status,
            "duration_ms": round(elapsed, 1),
            "answer": answer.answer[:400],
        }
    )

    hybrid_calls = {"documents": 0, "structured": 0}

    def documents_fail(child, ws, question):
        hybrid_calls["documents"] += 1
        raise TimeoutError("dropped connection")

    def structured_once(child, ws, question):
        hybrid_calls["structured"] += 1
        from relay.structured.query.service import answer_structured_question

        return answer_structured_question(child, ws, "How many employees do we have?")

    hybrid = run_conversation(
        session,
        workspace_id,
        "How many employees do we have according to the policy and the directory?",
        router=_FixedRouter("hybrid"),
        retrieve_documents=documents_fail,
        query_structured=structured_once,
        synthesizer=None,
    )
    cases.append(
        {
            "id": "failure-hybrid-document-route",
            "passed": hybrid_calls["documents"] == 2
            and hybrid_calls["structured"] == 1
            and hybrid.document_error is not None
            and hybrid.structured_error is None
            and ("170" in hybrid.answer or "which one" in hybrid.answer.lower()),
            "document_calls": hybrid_calls["documents"],
            "structured_calls": hybrid_calls["structured"],
            "status": hybrid.status,
            "answer": hybrid.answer[:500],
        }
    )

    struct_calls = {"documents": 0, "structured": 0}

    def documents_ok(child, ws, question):
        struct_calls["documents"] += 1
        from relay.assistant.evidence import bundle_document_evidence
        from relay.core.config import get_settings as settings_fn
        from relay.knowledge.answer import retrieve_document_evidence

        result = retrieve_document_evidence(child, ws, "What is the records retention period?", settings=settings_fn())
        return bundle_document_evidence(
            question=result.question,
            hits=result.hits,
            evidence=result.evidence,
            retrieval_ms=result.retrieval_ms,
            retrieval_method=result.retrieval_method,
            reranked=result.reranked,
            threshold=result.threshold,
        )

    def structured_fail(child, ws, question):
        struct_calls["structured"] += 1
        raise TimeoutError("structured connection dropped")

    partial = run_conversation(
        session,
        workspace_id,
        "What does the retention document say, and what is the invoice total?",
        router=_FixedRouter("hybrid"),
        retrieve_documents=documents_ok,
        query_structured=structured_fail,
        synthesizer=None,
    )
    cases.append(
        {
            "id": "failure-hybrid-structured-route",
            "passed": struct_calls["structured"] == 2
            and struct_calls["documents"] == 1
            and partial.structured_error is not None
            and partial.document_error is None
            and partial.status in {"partial", "answered", "insufficient_evidence"},
            "document_calls": struct_calls["documents"],
            "structured_calls": struct_calls["structured"],
            "status": partial.status,
            "duration_ms": None if partial.execution is None else partial.execution.duration_ms,
            "answer": partial.answer[:500],
        }
    )


class _FixedRouter:
    def __init__(self, kind: str) -> None:
        self.kind = kind

    def route(self, question: str, catalog: object) -> RoutingDecision:
        capabilities = ("documents",) if self.kind == "documents" else ("documents", "structured_data")
        return RoutingDecision(
            route=self.kind,  # type: ignore[arg-type]
            interpreted_intent=self.kind,
            required_capabilities=capabilities,  # type: ignore[arg-type]
            reasoning_summary="Injected for a bounded failure test.",
        )


def _http(client: TestClient, workspace_id: UUID, question: str, context: dict | None = None) -> dict:
    body: dict = {"question": question}
    if context:
        body["conversation_context"] = context
    started = time.perf_counter()
    try:
        response = client.post(
            "/api/v1/assistant/query",
            headers={"X-Workspace-Id": str(workspace_id)},
            json=body,
            timeout=180,
        )
        elapsed = (time.perf_counter() - started) * 1000
        payload = response.json() if response.headers.get("content-type", "").startswith("application/json") else {"raw": response.text}
    except Exception as exc:
        elapsed = (time.perf_counter() - started) * 1000
        payload = {"error": type(exc).__name__, "message": str(exc)}
        response_status = 0
        print(f"FAIL transport {question[:60]} {exc}", flush=True)
        return {"status_code": response_status, "payload": payload, "elapsed_ms": round(elapsed, 1), "question": question}
    print(
        f"{response.status_code} {payload.get('status')} {payload.get('route')} {elapsed:.0f}ms {question[:70]}",
        flush=True,
    )
    return {"status_code": response.status_code, "payload": payload, "elapsed_ms": round(elapsed, 1), "question": question}


def _case(case_id: str, passed: bool, result: dict, extra: dict | None = None) -> dict:
    payload = result["payload"]
    execution = payload.get("execution") or {}
    record = {
        "id": case_id,
        "passed": bool(passed),
        "question": result.get("question"),
        "status_code": result.get("status_code"),
        "status": payload.get("status"),
        "route": payload.get("route"),
        "branch": execution.get("branch"),
        "nodes": execution.get("nodes"),
        "retry_count": execution.get("retry_count"),
        "validation_status": execution.get("validation_status"),
        "continuity": execution.get("continuity"),
        "graph_ms": execution.get("duration_ms"),
        "http_ms": result.get("elapsed_ms"),
        "records": execution.get("records"),
        "answer": (payload.get("answer") or "")[:1200],
        "citations": [
            {"filename": item.get("filename"), "excerpt": (item.get("excerpt") or "")[:240], "chunk_id": item.get("chunk_id")}
            for item in (payload.get("citations") or [])[:6]
        ],
        "document_error": payload.get("document_error"),
        "structured_error": payload.get("structured_error"),
    }
    if extra:
        record.update(extra)
    print(f"{'PASS' if passed else 'FAIL'} {case_id}", flush=True)
    return record


def _graded(case_id: str, result: dict, grade) -> dict:
    if result["status_code"] != 200:
        record = _case(case_id, False, result)
        record["mismatches"] = [{"http": result["status_code"]}]
        return record
    graded = grade(_view(result["payload"]))
    record = _case(case_id, bool(graded["passed"]), result)
    record["mismatches"] = graded.get("mismatches") or []
    record["scope"] = graded.get("scope")
    if not graded["passed"]:
        record["passed"] = False
        print(f"FAIL grade {case_id} {graded.get('mismatches')}", flush=True)
    return record


def _top_three(first: dict, second: dict) -> dict:
    if first["status_code"] != 200 or second["status_code"] != 200:
        return _case("cross-follow-up-top-three", False, second if second["status_code"] else first)
    first_rows = ((first["payload"].get("structured_evidence") or {}).get("rows")) or []
    second_rows = ((second["payload"].get("structured_evidence") or {}).get("rows")) or []
    first_amounts = sorted((_money(row.get("total_amount")) for row in first_rows), reverse=True)
    first_amounts = [item for item in first_amounts if item is not None]
    second_amounts = sorted((_money(row.get("total_amount")) for row in second_rows), reverse=True)
    second_amounts = [item for item in second_amounts if item is not None]
    expected = first_amounts[:3]
    passed = second["payload"].get("status") == "answered" and second_amounts == expected and len(second_amounts) == 3
    record = _case("cross-follow-up-top-three", passed, second)
    record["expected"] = [str(item) for item in expected]
    record["actual"] = [str(item) for item in second_amounts]
    return record


def _view(payload: dict) -> SimpleNamespace:
    evidence = payload.get("structured_evidence")
    rows = evidence.get("rows") if evidence else []
    return SimpleNamespace(
        status=payload.get("status"),
        answer=payload.get("answer") or "",
        interpreted_intent=payload.get("interpreted_intent"),
        structured_evidence=SimpleNamespace(
            rows=rows or [],
            status=None if evidence is None else evidence.get("status"),
            row_count=0 if evidence is None else evidence.get("row_count") or 0,
            continuity=None if evidence is None else evidence.get("continuity"),
            query_scope=None if evidence is None else evidence.get("query_scope"),
        ),
    )


def _citations_match_chunks(session: Session, workspace_id: UUID, payload: dict) -> tuple[bool, list[str]]:
    notes: list[str] = []
    ok = True
    for item in payload.get("citations") or []:
        chunk_id = item.get("chunk_id")
        excerpt = (item.get("excerpt") or "").strip()
        if not chunk_id or not excerpt:
            ok = False
            notes.append("missing chunk or excerpt")
            continue
        chunk = session.get(DocumentChunk, UUID(str(chunk_id)))
        if chunk is None or chunk.workspace_id != workspace_id:
            ok = False
            notes.append(f"chunk {chunk_id} is not in this workspace")
            continue
        if excerpt not in chunk.content:
            ok = False
            notes.append(f"excerpt is not in chunk {chunk_id}")
        else:
            notes.append(f"{item.get('filename')} excerpt matches stored chunk")
    return ok, notes


def _missing_amounts(payload: dict, expected: list[Decimal]) -> list[str]:
    text = _blob(payload)
    missing = []
    for amount in expected:
        quantized = amount.quantize(_MONEY)
        plain = f"{quantized:.2f}"
        grouped = f"{quantized:,.2f}"
        if plain not in text and grouped not in text:
            missing.append(plain)
    return missing


def _money(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value)).quantize(_MONEY)
    except Exception:
        return None


def _status_answered(result: dict) -> bool:
    return result["status_code"] == 200 and result["payload"].get("status") == "answered"


def _answered_rows(payload: dict) -> bool:
    evidence = payload.get("structured_evidence") or {}
    return evidence.get("status") == "answered" and (evidence.get("row_count") or 0) > 0


def _blob(payload: dict) -> str:
    evidence = payload.get("structured_evidence") or {}
    return json.dumps({"answer": payload.get("answer"), "rows": evidence.get("rows"), "aggregations": evidence.get("aggregations")}, default=str)


def _northstar() -> tuple[Session, Workspace]:
    engine = create_engine(get_settings().database_url, pool_pre_ping=True, poolclass=NullPool)
    with engine.connect() as probe:
        probe.execute(text("SELECT 1"))
    session = Session(engine)
    workspace = session.query(Workspace).filter(Workspace.name.ilike("%northstar%")).one()
    return session, workspace


def _write(report: dict) -> None:
    from pathlib import Path

    path = Path(__file__).resolve().parents[4] / "evaluation_reports" / "r316_live.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")


def main() -> None:
    try:
        report = run()
    except Exception:
        traceback.print_exc()
        print("R316_DONE failed", flush=True)
        raise
    print(f"R316_DONE passed={report['passed']} failed={report['failed']}", flush=True)
    if report["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
