"""Live Northstar acceptance for cross-dataset execution."""

import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from relay.core.config import get_settings
from relay.models import Workspace
from relay.structured.evaluation.r314_execute import grade_r314


def test_live_northstar_r314_cross_dataset():
    session, workspace = _northstar_session()
    if session is None:
        pytest.skip(str(workspace))
    try:
        report = grade_r314(session, workspace.id)
        path = Path(__file__).resolve().parents[2] / "evaluation_reports" / "r314_live.json"
        path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        assert report["failed"] == 0, report["cases"]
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
