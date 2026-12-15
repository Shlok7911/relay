"""Live Northstar acceptance for R3.8.

Skips when Postgres or the Northstar workspace is not available.
Passing means the executed figures match the independent CSV totals.
"""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from relay.core.config import get_settings
from relay.main import create_app
from relay.models import Workspace
from relay.structured.evaluation.execute_grade import benchmark_headcount, grade_execution
from relay.structured.evaluation.grade import grade_benchmark, render_report
from relay.structured.evaluation.plan_grade import grade_plans
from relay.structured.evaluation.report import build_report, dump_report

_SCENARIOS = (
    ("What was our transaction expenditure in 2025?", "answered", ("Currencies were not combined", "transaction_date")),
    ("Show transaction expenditure by quarter in 2025.", "answered", ("Currencies were not combined", "quarter")),
    ("Show Engineering expenditure above 10000 QAR.", "answered", ("not summed", "Engineering")),
    ("What were our reported operating expenses in 2025?", "answered", ("USD",)),
    ("Compare operating expenses with transaction expenditure in 2025.", "answered", ("No variance", "different metrics")),
    ("Compare quarterly department budgets with actual expenditure.", "answered", ("No variance", "currency")),
    ("Show project expenditure by quarter.", "clarification_needed", ("expenditure date",)),
    ("How much did we spend last quarter?", "clarification_needed", ("expenditure",)),
    ("What is the Engineering quarterly budget in QAR?", "clarification_needed", ("currency",)),
)


def test_live_northstar_numerical_evaluation(tmp_path: Path):
    session, workspace = _northstar_session()
    if session is None:
        pytest.skip(workspace)
    try:
        intent = grade_benchmark()
        plans = grade_plans()
        with benchmark_headcount(session, workspace.id):
            numerical = grade_execution(session, workspace.id)
        payload = build_report(intent, plans, numerical, workspace=workspace.name)
        report_path = Path(__file__).resolve().parents[2] / "evaluation_reports" / "r38_report.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(dump_report(payload), encoding="utf-8")
        (tmp_path / "r38_report.json").write_text(json.dumps({"failed": numerical.failed}), encoding="utf-8")
        assert intent.failed == 0, render_report(intent)
        assert plans.failed == 0, plans.failures
        assert numerical.failed == 0, payload["failure_attribution"]
    finally:
        session.close()


def test_live_northstar_assistant_scenarios():
    session, workspace = _northstar_session()
    if session is None:
        pytest.skip(workspace)
    session.close()
    client = TestClient(create_app())
    headers = {"X-Workspace-Id": str(workspace.id)}
    context = None
    first = _ask(client, headers, "Show transaction expenditure in 2025.", context)
    assert first["status"] == "answered", first["answer"]
    assert "Currencies were not combined" in first["answer"]
    context = first["conversation_context"]
    quarter = _ask(client, headers, "Break that down by quarter.", context)
    assert quarter["status"] == "answered", quarter["answer"]
    assert "quarter" in quarter["answer"].lower()
    context = quarter["conversation_context"]
    engineering = _ask(client, headers, "Only Engineering.", context)
    assert engineering["status"] == "answered", engineering["answer"]
    assert "Engineering" in engineering["answer"]
    invoices = _ask(client, headers, "Show invoice totals by month.", None)
    assert invoices["status"] == "answered", invoices["answer"]
    paid = _ask(client, headers, "Only paid invoices.", invoices["conversation_context"])
    assert paid["status"] == "answered", paid["answer"]
    assert "paid" in paid["answer"].lower()
    for question, status, phrases in _SCENARIOS:
        body = _ask(client, headers, question, None)
        assert body["status"] == status, (question, body["status"], body["answer"])
        for phrase in phrases:
            assert phrase.lower() in body["answer"].lower(), (question, phrase, body["answer"])
        if "variance" in question.lower() or question.startswith("Compare"):
            comparison = (body.get("structured_evidence") or {}).get("comparison") or {}
            assert comparison.get("variance_calculated") is False


def _ask(client: TestClient, headers: dict[str, str], question: str, context) -> dict:
    payload = {"question": question}
    if context is not None:
        payload["conversation_context"] = context
    response = client.post("/api/v1/assistant/query", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def _northstar_session():
    try:
        engine = create_engine(get_settings().database_url, pool_pre_ping=True, poolclass=NullPool)
        with engine.connect() as probe:
            probe.execute(text("SELECT 1"))
    except Exception as exc:
        return None, f"database is not reachable: {exc}"
    session = Session(engine)
    workspace = session.query(Workspace).filter(Workspace.name.ilike("%northstar%")).one_or_none()
    if workspace is None:
        session.close()
        engine.dispose()
        return None, "Northstar workspace is not loaded"
    return session, workspace
