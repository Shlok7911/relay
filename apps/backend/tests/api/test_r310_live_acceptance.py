"""Live Northstar acceptance for R3.10 FX conversion and governance parity."""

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
from relay.structured.evaluation.r310_execute import grade_r310_execution, r310_cases
from relay.structured.evaluation.report import build_report, dump_report


def test_live_northstar_r38_still_passes():
    session, workspace = _northstar_session()
    if session is None:
        pytest.skip(workspace)
    try:
        intent = grade_benchmark()
        plans = grade_plans()
        with benchmark_headcount(session, workspace.id):
            numerical = grade_execution(session, workspace.id)
        assert intent.failed == 0, render_report(intent)
        assert plans.failed == 0, plans.failures
        assert numerical.failed == 0, numerical.failures
    finally:
        session.close()


def test_live_northstar_r310_converted_totals():
    session, workspace = _northstar_session()
    if session is None:
        pytest.skip(workspace)
    try:
        report = grade_r310_execution(session, workspace.id)
        path = Path(__file__).resolve().parents[2] / "evaluation_reports" / "r310_report.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "benchmark": "r3.10",
            "evaluated": report.evaluated,
            "passed": report.passed,
            "failed": report.failed,
            "failures": [item.as_dict() for item in report.failures],
            "turns": report.case_results,
            "cases": [
                {"id": case_id, "question": question, "status": expected.status}
                for case_id, question, expected in r310_cases()
            ],
        }
        path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        assert report.failed == 0, payload["failures"]
    finally:
        session.close()


def test_live_northstar_r310_assistant_scenarios():
    session, workspace = _northstar_session()
    if session is None:
        pytest.skip(workspace)
    session.close()
    client = TestClient(create_app())
    headers = {"X-Workspace-Id": str(workspace.id)}
    budget = _ask(client, headers, "Compare Engineering's budget against actual expenditure in USD.")
    assert budget["status"] in {"answered", "clarification_needed"}
    assert "currency" in budget["answer"].lower()
    assert "variance" not in budget["answer"].lower() or "no" in budget["answer"].lower()
    qar = _ask(client, headers, "What is QAR 100,000 in USD today?")
    assert qar["status"] in {"unsupported", "clarification_needed", "answered"}
    if qar["status"] == "answered":
        assert "indicative" in qar["answer"].lower()
    else:
        assert "rate" in qar["answer"].lower() or "qar" in qar["answer"].lower() or "currency" in qar["answer"].lower()
    gbp = _ask(client, headers, "What is GBP 100000 in USD today?")
    assert gbp["status"] in {"answered", "unsupported"}
    if gbp["status"] == "answered":
        assert "indicative" in gbp["answer"].lower()
        assert "frankfurter" in gbp["answer"].lower() or "reference" in gbp["answer"].lower()


def _ask(client: TestClient, headers: dict[str, str], question: str) -> dict:
    response = client.post("/api/v1/assistant/query", headers=headers, json={"question": question})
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
