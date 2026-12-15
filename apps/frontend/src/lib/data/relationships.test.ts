import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  canApproveRelationship,
  cardinalityPlainLabel,
  matchesAudienceFilter,
  parseRelationshipList,
  queryUseLabel,
  relationshipConnectionSummary,
  relationshipLimitation,
  relationshipStatusLabel,
  type GovernedRelationship,
} from "./relationships";

describe("relationship catalog parsing", () => {
  it("reads evidence without treating a candidate as approved", () => {
    const rows = parseRelationshipList({
      relationships: [
        {
          id: "11111111-1111-4111-8111-111111111111",
          source_dataset_id: "22222222-2222-4222-8222-222222222222",
          source_table_id: "33333333-3333-4333-8333-333333333333",
          source_column_id: "44444444-4444-4444-8444-444444444444",
          target_dataset_id: "55555555-5555-4555-8555-555555555555",
          target_table_id: "66666666-6666-4666-8666-666666666666",
          target_column_id: "77777777-7777-4777-8777-777777777777",
          relationship_type: "primary_to_foreign",
          cardinality: "many_to_one",
          discovery_method: "semantic_role",
          confidence: "0.9000",
          validation_status: "high_confidence_candidate",
          approval_status: "pending",
          fan_out_risk: "controlled",
          safe_for_execution: false,
          explanation: "Coverage is complete. Discovery does not approve this relationship.",
          evidence: { overlap_count: 12, referential_coverage: "1.0000", warnings: ["Blank keys are excluded."] },
        },
      ],
    });
    assert.ok(rows);
    assert.equal(rows[0].approval_status, "pending");
    assert.equal(rows[0].safe_for_execution, false);
    assert.equal(rows[0].evidence.overlap_count, 12);
    assert.equal(rows[0].block_reason, null);
  });

  it("keeps an executable relationship distinct from one that still needs approval", () => {
    const pending: GovernedRelationship = {
      id: "1",
      source_dataset_id: "",
      source_table_id: "",
      source_column_id: "",
      target_dataset_id: "",
      target_table_id: "",
      target_column_id: "",
      relationship_type: "business_key",
      cardinality: "many_to_one",
      discovery_method: "value_overlap",
      confidence: "0.9",
      validation_status: "high_confidence_candidate",
      approval_status: "pending",
      fan_out_risk: "controlled",
      safe_for_execution: false,
      explanation: null,
      evidence: {},
      block_reason: "Approval is required. A discovered relationship is not executable.",
      decision_actor: null,
      decision_at: null,
    };
    assert.match(queryUseLabel(pending), /Approval is required/);
    assert.match(
      queryUseLabel({ ...pending, safe_for_execution: true, block_reason: null, approval_status: "approved" }),
      /Available to cross-dataset/,
    );
  });
});

describe("relationship plain-language helpers", () => {
  const base: GovernedRelationship = {
    id: "1",
    source_dataset_id: "",
    source_table_id: "",
    source_column_id: "",
    target_dataset_id: "",
    target_table_id: "",
    target_column_id: "",
    relationship_type: "business_key",
    cardinality: "many_to_one",
    discovery_method: "semantic_role",
    confidence: "0.9",
    validation_status: "high_confidence_candidate",
    approval_status: "pending",
    fan_out_risk: "controlled",
    safe_for_execution: false,
    explanation: null,
    evidence: {
      source_dataset: "Purchase orders",
      target_dataset: "Invoices",
      source_column: "po_number",
      target_column: "po_number",
    },
    block_reason: "Approval is required. A discovered relationship is not executable.",
    decision_actor: null,
    decision_at: null,
  };

  it("explains connections without requiring database vocabulary", () => {
    assert.match(relationshipConnectionSummary(base), /Purchase orders connects to Invoices through po_number/);
    assert.equal(cardinalityPlainLabel("many_to_one"), "Many records can connect to one record");
    assert.equal(relationshipStatusLabel(base), "Candidate — not approved");
    assert.match(relationshipLimitation(base) ?? "", /Approval is required/);
  });

  it("separates usable relationships from candidates in audience filters", () => {
    assert.equal(matchesAudienceFilter(base, "usable"), false);
    assert.equal(matchesAudienceFilter(base, "needs_attention"), true);
    assert.equal(
      matchesAudienceFilter({ ...base, safe_for_execution: true, approval_status: "approved", block_reason: null }, "usable"),
      true,
    );
  });

  it("preserves approve gating for stale and unsafe rows", () => {
    assert.equal(canApproveRelationship(base), true);
    assert.equal(canApproveRelationship({ ...base, validation_status: "stale" }), false);
    assert.equal(canApproveRelationship({ ...base, fan_out_risk: "unsafe" }), false);
  });
});
