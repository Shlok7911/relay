"""Live Northstar acceptance for R3.11 coverage and completeness."""

import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from relay.core.config import get_settings
from relay.models import Workspace
from relay.structured.evaluation.r310_execute import grade_r310_execution
from relay.structured.evaluation.r311_execute import grade_r311_execution


def test_live_northstar_r310_still_passes():
    session, workspace = _northstar_session()
    if session is None:
        pytest.skip(workspace)
    try:
        report = grade_r310_execution(session, workspace.id)
        assert report.failed == 0, report.failures
    finally:
        session.close()


def test_live_northstar_r311_converted_totals():
    session, workspace = _northstar_session()
    if session is None:
        pytest.skip(workspace)
    try:
        report = grade_r311_execution(session, workspace.id)
        path = Path(__file__).resolve().parents[2] / "evaluation_reports" / "r311_report.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "benchmark": "r3.11",
            "evaluated": report.evaluated,
            "passed": report.passed,
            "failed": report.failed,
            "failures": [item.as_dict() for item in report.failures],
            "turns": report.case_results,
        }
        path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        assert report.failed == 0, payload["failures"]
    finally:
        session.close()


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
