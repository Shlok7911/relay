"""R3.9 data correction: project_register.start_date hire_date -> project_start_date.

Deterministic, workspace-scoped, and safe to rerun. It changes only the
stored semantic role of that one column and writes an audit row recording
the original role, corrected role, reason and provenance. Source cell
values are never touched.

Usage: python scripts/correct_project_start_date.py [--workspace NAME]
Defaults to the workspace whose name contains "Northstar".
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from relay.core.config import get_settings
from relay.models import Workspace
from relay.structured.governance import correct_project_start_date


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", default="Northstar")
    args = parser.parse_args()
    engine = create_engine(get_settings().database_url, pool_pre_ping=True, poolclass=NullPool)
    with Session(engine) as session:
        workspace = (
            session.query(Workspace).filter(Workspace.name.ilike(f"%{args.workspace}%")).one_or_none()
        )
        if workspace is None:
            print(f"workspace not found: {args.workspace}")
            return 1
        result = correct_project_start_date(session, workspace.id)
        session.commit()
        print({"workspace": workspace.name, **result})
    return 0 if result["status"] in {"corrected", "already_correct"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
