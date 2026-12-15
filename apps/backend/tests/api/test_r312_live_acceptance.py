"""Live Northstar acceptance for R3.12 valuation governance."""

import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from relay.core.config import get_settings
from relay.models import Workspace
from relay.structured.evaluation.r312_execute import grade_r312_execution


def test_live_northstar_r312_valuation_governance():
    session, workspace = _northstar_session()
    if session is None:
        pytest.skip(workspace)
    try:
        stored = session.execute(text("SELECT DISTINCT provider, rate_type FROM exchange_rates")).all()
        kinds = {(row.provider, row.rate_type) for row in stored}
        for provider, rate_type in kinds:
            if provider == "frankfurter":
                assert rate_type == "reference"
            if provider == "qcb":
                assert rate_type == "official_buy"
            assert rate_type not in {"settlement", "accounting_approved"}
        report = grade_r312_execution(session, workspace.id)
        path = Path(__file__).resolve().parents[2] / "evaluation_reports" / "r312_report.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "benchmark": "r3.12",
            "evaluated": report.evaluated,
            "passed": report.passed,
            "failed": report.failed,
            "failures": [item.as_dict() for item in report.failures],
            "turns": report.case_results,
            "stored_rate_types": sorted(f"{provider}:{rate_type}" for provider, rate_type in kinds),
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
