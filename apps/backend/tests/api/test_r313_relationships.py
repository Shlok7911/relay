"""Governed relationship discovery, approval, isolation, and stale versions."""

from uuid import uuid4

from sqlalchemy import select

from relay.models.structured import GovernedRelationship, StructuredTable
from relay.models.tables import Workspace
from relay.structured.pipeline import upload_dataset, upload_version
from relay.structured.query.catalog_loader import load_workspace_catalog
from relay.structured.relationships.discover import discover_relationships
from relay.structured.relationships.store import approve_relationship, reject_relationship


def _workspace(session, name: str) -> Workspace:
    ws = Workspace(name=name, slug=f"{name}-{uuid4().hex[:8]}")
    session.add(ws)
    session.commit()
    return ws


def _upload(session, workspace_id, filename, csv_text, temp_dir):
    dataset, version = upload_dataset(
        session,
        workspace_id,
        filename,
        csv_text.encode(),
        max_bytes=5 * 1024 * 1024,
        temp_root=temp_dir,
    )
    session.commit()
    return dataset, version


def test_discovery_does_not_approve_and_other_workspaces_cannot_see_it(session, temp_dir):
    left = _workspace(session, "Rel A")
    right = _workspace(session, "Rel B")
    _upload(session, left.id, "vendors.csv", "vendor_id,vendor_name\nV-1,Helix\nV-2,Acme\n", temp_dir)
    _upload(
        session,
        left.id,
        "invoices.csv",
        "invoice_number,vendor_id,amount,currency\nINV-1,V-1,10,QAR\nINV-2,V-1,15,QAR\n",
        temp_dir,
    )
    rows = discover_relationships(session, left.id)
    session.commit()
    assert rows
    assert all(row.approval_status == "pending" for row in rows)
    assert all(row.safe_for_execution is False for row in rows)
    vendor = next(
        row
        for row in rows
        if "vendor_id" in (row.evidence.get("source_column"), row.evidence.get("target_column"))
        and row.cardinality != "many_to_many"
    )
    assert vendor.validation_status in {"high_confidence_candidate", "needs_review"}
    assert int(vendor.evidence["overlap_count"]) >= 1
    hidden = discover_relationships(session, right.id)
    assert hidden == []
    catalog = load_workspace_catalog(session, left.id)
    assert catalog.relationships == ()


def test_approval_enables_the_join_and_rejection_blocks_it(session, temp_dir):
    ws = _workspace(session, "Approve")
    _upload(session, ws.id, "vendors.csv", "vendor_id,vendor_name\nV-1,Helix\n", temp_dir)
    _upload(
        session,
        ws.id,
        "invoices.csv",
        "invoice_number,vendor_id,amount,currency\nINV-1,V-1,10,QAR\n",
        temp_dir,
    )
    rows = discover_relationships(session, ws.id)
    session.commit()
    vendor = next(
        row
        for row in rows
        if "vendor_id" in (row.evidence.get("source_column"), row.evidence.get("target_column"))
    )
    reject_relationship(session, ws.id, vendor.id)
    session.commit()
    assert load_workspace_catalog(session, ws.id).relationships == ()
    rediscovered = discover_relationships(session, ws.id)
    session.commit()
    again = next(row for row in rediscovered if row.id == vendor.id)
    assert again.approval_status == "rejected"
    assert again.safe_for_execution is False


def test_new_dataset_version_stales_the_relationship(session, temp_dir):
    ws = _workspace(session, "Stale")
    _upload(session, ws.id, "vendors.csv", "vendor_id,vendor_name\nV-1,Helix\n", temp_dir)
    invoices, _version = _upload(
        session,
        ws.id,
        "invoices.csv",
        "invoice_number,vendor_id,amount,currency\nINV-1,V-1,10,QAR\n",
        temp_dir,
    )
    rows = discover_relationships(session, ws.id)
    vendor = next(
        row
        for row in rows
        if "vendor_id" in (row.evidence.get("source_column"), row.evidence.get("target_column"))
        and row.fan_out_risk != "unsafe"
    )
    approve_relationship(session, ws.id, vendor.id, actor="reviewer-1")
    session.commit()
    assert vendor.provenance["decisions"][-1]["action"] == "approved"
    assert vendor.provenance["decisions"][-1]["actor"] == "reviewer-1"
    assert load_workspace_catalog(session, ws.id).relationships

    upload_version(
        session,
        ws.id,
        invoices.id,
        "invoices_v2.csv",
        b"invoice_number,vendor_id,amount,currency\nINV-9,V-1,20,QAR\n",
        max_bytes=5 * 1024 * 1024,
        temp_root=temp_dir,
    )
    session.commit()
    stored = session.get(GovernedRelationship, vendor.id)
    assert stored.validation_status == "stale"
    assert stored.safe_for_execution is False
    assert load_workspace_catalog(session, ws.id).relationships == ()
    assert session.scalar(select(StructuredTable).where(StructuredTable.workspace_id == ws.id)) is not None
