"""Live Northstar acceptance for R3.9. Skips without the live workspace.

Independent CSV counts: employee_reference.csv and employee_directory.csv
each contain 170 data rows (verified by counting the source files). The
configured source is cleared again in `finally` so the workspace returns
to its R3.8 state.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from relay.core.config import get_settings
from relay.main import create_app
from relay.models import Workspace

EXPECTED_ROWS = 170


def test_live_northstar_r39_headcount_and_governance():
    session, workspace = _northstar_session()
    if session is None:
        pytest.skip(workspace)
    workspace_id = workspace.id
    session.close()
    client = TestClient(create_app())
    headers = {"X-Workspace-Id": str(workspace_id)}

    datasets = client.get("/api/v1/datasets", headers=headers).json()["datasets"]
    by_name = {item["name"]: item for item in datasets}
    assert "employee_directory" in by_name and "employee_reference" in by_name

    # Baseline: no configured source -> clarification (R3.8 behaviour).
    baseline = client.get("/api/v1/datasets/headcount-source", headers=headers).json()
    assert baseline["status"] in {"unconfigured", "unavailable", "configured"}
    previous = baseline if baseline["status"] == "configured" else None
    try:
        cleared = client.put("/api/v1/datasets/headcount-source", headers=headers, json={"dataset_id": None})
        assert cleared.json()["status"] == "unconfigured"
        unconfigured = _ask(client, headers, "How many employees are in the company?", None)
        assert unconfigured["status"] == "clarification_needed", unconfigured["answer"]

        configured = client.put(
            "/api/v1/datasets/headcount-source", headers=headers,
            json={"dataset_id": by_name["employee_directory"]["id"]},
        )
        assert configured.json()["status"] == "configured"

        answer = _ask(client, headers, "How many employees do we have?", None)
        assert answer["status"] == "answered", answer["answer"]
        assert "employee directory" in answer["answer"]
        assert f": {EXPECTED_ROWS}" in answer["answer"] or f" {EXPECTED_ROWS}" in answer["answer"]

        grouped = _ask(client, headers, "Break that down by department.", answer["conversation_context"])
        assert grouped["status"] == "answered", grouped["answer"]
        assert "employee directory" in grouped["answer"]
        assert "Engineering: 25" in grouped["answer"]

        filtered = _ask(client, headers, "Only show Engineering.", grouped["conversation_context"])
        assert filtered["status"] == "answered", filtered["answer"]
        assert "Engineering" in filtered["answer"]

        explicit = _ask(client, headers, "How many employees are in employee_reference?", None)
        assert explicit["status"] == "answered", explicit["answer"]
        assert "employee reference" in explicit["answer"]

        # Budget currency stays unknown; project dates stay project dates.
        qar = _ask(client, headers, "What is the Engineering quarterly budget in QAR?", None)
        assert qar["status"] == "clarification_needed", qar["answer"]
        assert "does not record a currency" in qar["answer"]
        by_quarter = _ask(client, headers, "Show project expenditure by quarter.", None)
        assert by_quarter["status"] == "clarification_needed", by_quarter["answer"]

        budgets = client.get(
            f"/api/v1/datasets/{by_name['department_budgets_quarterly']['id']}/currency-metadata",
            headers=headers,
        ).json()
        assert budgets["status"] == "not_recorded", budgets
    finally:
        if previous:
            client.put(
                "/api/v1/datasets/headcount-source", headers=headers,
                json={"dataset_id": previous["dataset_id"]},
            )
        else:
            client.put("/api/v1/datasets/headcount-source", headers=headers, json={"dataset_id": None})


def _ask(client, headers, question, context):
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
            from sqlalchemy import text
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
