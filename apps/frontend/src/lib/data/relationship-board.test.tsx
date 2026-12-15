import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { RelationshipBoard } from "@/components/data/relationship-board";
import type { GovernedRelationship } from "@/lib/data/relationships";

const approved: GovernedRelationship = {
  id: "11111111-1111-4111-8111-111111111111",
  source_dataset_id: "s",
  source_table_id: "st",
  source_column_id: "sc",
  target_dataset_id: "t",
  target_table_id: "tt",
  target_column_id: "tc",
  relationship_type: "business_key",
  cardinality: "many_to_one",
  discovery_method: "semantic_role",
  confidence: "0.95",
  validation_status: "approved",
  approval_status: "approved",
  fan_out_risk: "controlled",
  safe_for_execution: true,
  explanation: "Purchase orders connect to invoices through their purchase order number.",
  evidence: {
    source_dataset: "Purchase orders",
    target_dataset: "Invoices",
    source_column: "po_number",
    target_column: "po_number",
    referential_coverage: "1.0000",
    overlap_count: 42,
  },
  block_reason: null,
  decision_actor: "reviewer",
  decision_at: "2026-12-15T10:00:00.000Z",
};

const candidate: GovernedRelationship = {
  ...approved,
  id: "22222222-2222-4222-8222-222222222222",
  validation_status: "high_confidence_candidate",
  approval_status: "pending",
  safe_for_execution: false,
  explanation: "Coverage is complete. Discovery does not approve this relationship.",
  block_reason: "Approval is required. A discovered relationship is not executable.",
  decision_actor: null,
  decision_at: null,
  evidence: {
    source_dataset: "Employees",
    target_dataset: "Departments",
    source_column: "department_id",
    target_column: "id",
    warnings: ["Blank keys are excluded."],
  },
};

describe("RelationshipBoard product UX", () => {
  it("renders approved and unapproved connections in plain language", () => {
    const html = renderToStaticMarkup(
      <RelationshipBoard initialRelationships={[approved, candidate]} initialGraph={null} initialError={null} />,
    );
    assert.match(html, /Purchase orders/);
    assert.match(html, /Invoices/);
    assert.match(html, /Purchase orders connect to invoices through their purchase order number/);
    assert.match(html, /Approved and usable/);
    assert.match(html, /Candidate — not approved/);
    assert.match(html, /Approval is required/);
    assert.match(html, /Technical details/);
    assert.match(html, /Advanced relationship tools/);
    assert.match(html, /Cards/);
    assert.match(html, /Connection map/);
    assert.equal(html.includes(">Discover candidates<"), false);
    assert.equal(html.includes(">Revalidate<"), false);
  });

  it("keeps approve and reject controls behind technical details until expanded", () => {
    const html = renderToStaticMarkup(
      <RelationshipBoard initialRelationships={[candidate]} initialGraph={null} initialError={null} />,
    );
    assert.equal(html.includes(">Approve<"), false);
    assert.equal(html.includes(">Reject<"), false);
    assert.match(html, /Technical details/);
  });

  it("shows empty, loading-ready, and error states", () => {
    const empty = renderToStaticMarkup(
      <RelationshipBoard initialRelationships={[]} initialGraph={null} initialError={null} />,
    );
    assert.match(empty, /No connections yet/);

    const errored = renderToStaticMarkup(
      <RelationshipBoard
        initialRelationships={[]}
        initialGraph={null}
        initialError="The relationship catalog could not be read."
      />,
    );
    assert.match(errored, /The relationship catalog could not be read/);
    assert.match(errored, /role="alert"/);
  });

  it("does not imply an unapproved candidate is executable", () => {
    const html = renderToStaticMarkup(
      <RelationshipBoard initialRelationships={[candidate]} initialGraph={null} initialError={null} />,
    );
    assert.equal(html.includes("Approved and usable"), false);
    assert.match(html, /Not used by queries|Approval is required/);
  });

  it("exposes the connection map as an optional view control", () => {
    const html = renderToStaticMarkup(
      <RelationshipBoard initialRelationships={[approved]} initialGraph={null} initialError={null} />,
    );
    assert.match(html, /aria-label="Relationship view"/);
    assert.match(html, /Connection map/);
    assert.match(html, /Cards/);
  });
});
