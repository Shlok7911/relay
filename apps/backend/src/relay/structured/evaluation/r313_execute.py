"""Run Northstar relationship discovery and an independent question check.

Discovery results are printed by ``python -m relay.structured.evaluation.r313_execute``.
Approvals are not applied. The product default remains human review.
"""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from relay.core.config import get_settings
from relay.models import Workspace
from relay.structured.evaluation.ground_truth_r313 import (
    invoice_counts_by_po,
    payment_ledger_present,
    purchase_orders_without_invoices,
)
from relay.structured.relationships.discover import discover_relationships


def discover_northstar(session: Session):
    workspace = session.query(Workspace).filter(Workspace.name.ilike("%northstar%")).one_or_none()
    if workspace is None:
        return None, []
    rows = discover_relationships(session, workspace.id)
    return workspace, rows


def main() -> None:
    engine = create_engine(get_settings().database_url)
    session = Session(engine)
    try:
        workspace, rows = discover_northstar(session)
        if workspace is None:
            print("Northstar workspace is not loaded")
            return
        session.commit()
        print(f"workspace {workspace.name} candidates {len(rows)}")
        print(f"payment_ledger {payment_ledger_present()}")
        print(f"purchase_orders_without_invoices {len(purchase_orders_without_invoices())}")
        print(f"purchase_orders_with_multiple_invoices {sum(1 for count in invoice_counts_by_po().values() if count > 1)}")
        for row in sorted(rows, key=lambda item: (item.validation_status, str(item.confidence))):
            evidence = row.evidence or {}
            print(
                " | ".join(
                    [
                        row.validation_status,
                        row.approval_status,
                        row.cardinality,
                        row.fan_out_risk,
                        str(row.confidence),
                        f"{evidence.get('source_dataset')}.{evidence.get('source_column')}",
                        "->",
                        f"{evidence.get('target_dataset')}.{evidence.get('target_column')}",
                        f"coverage {evidence.get('referential_coverage')}",
                        f"overlap {evidence.get('overlap_count')}",
                        f"null {evidence.get('source_null_percentage')}",
                    ]
                )
            )
    finally:
        session.close()


if __name__ == "__main__":
    main()
