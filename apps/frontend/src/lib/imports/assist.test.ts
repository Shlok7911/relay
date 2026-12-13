import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  assistSnapshotFrom,
  proposalKey,
  representProposal,
  sameDraft,
  withAssistFields,
} from "@/lib/imports/assist";
import type { AssistSuggestion, SheetView } from "@/lib/imports/types";

function sheet(name: string, entity: string | null, columns: string[]): SheetView {
  return {
    name,
    header_row: 0,
    row_count: 1,
    column_count: columns.length,
    classified_entity: entity,
    classification_rank: entity ? 0.9 : 0.04,
    columns: columns.map((source_name, ordinal) => ({
      source_name,
      ordinal,
      inferred_type: "string",
      null_count: 0,
      null_ratio: 0,
      distinct_count: 1,
      distinct_ratio: 1,
      min_value: null,
      max_value: null,
      date_formats: {},
      currencies: {},
      sample_values: [],
      pattern_tags: [],
    })),
    relationship_candidates: [],
  };
}

function proposal(overrides: Partial<AssistSuggestion> = {}): AssistSuggestion {
  return {
    sheet_name: "Employees",
    source_field: "badge",
    canonical_entity: "employee",
    canonical_field: "job_title",
    suggestion_kind: "map",
    disposition: "map",
    confidence: 0.7,
    model_confidence: 0.81,
    review_required: true,
    current: true,
    alternatives: [],
    origin: "llm",
    ...overrides,
  };
}

const RUN_ID = "11111111-1111-4111-8111-111111111111";
const JOB_ID = "22222222-2222-4222-8222-222222222222";

function run(suggestions: AssistSuggestion[], status = "completed", failure: string | null = null) {
  return {
    job_id: JOB_ID,
    run_id: RUN_ID,
    attempt_number: 1,
    status,
    current: true,
    failure_code: failure,
    context_sha256: "a".repeat(64),
    schema_version: "1.0.0",
    structural_fingerprint: "b".repeat(64),
    saved_profile_id: null,
    saved_profile_version: null,
    provider: "openai",
    model: status === "fallback" ? "" : "gpt-test",
    prompt_version: "m8.1",
    reused: false,
    latest_attempt: null,
    suggestions,
  };
}

describe("assist responses", () => {
  it("records assist_disabled without treating it as a provider failure", () => {
    const snapshot = assistSnapshotFrom(409, {
      detail: { code: "assist_disabled", message: "Mapping assistance is disabled." },
    });
    assert.equal(snapshot.phase, "disabled");
    if (snapshot.phase === "disabled") assert.match(snapshot.message, /disabled/);
  });

  it("keeps provider_not_configured as a fallback run", () => {
    const snapshot = assistSnapshotFrom(200, run([], "fallback", "provider_not_configured"));
    assert.equal(snapshot.phase, "run");
    if (snapshot.phase === "run") {
      assert.equal(snapshot.run.status, "fallback");
      assert.equal(snapshot.run.failure_code, "provider_not_configured");
      assert.equal(snapshot.run.suggestions.length, 0);
    }
  });

  it("keeps a completed proposal and an empty completion", () => {
    const completed = assistSnapshotFrom(200, run([proposal()]));
    const empty = assistSnapshotFrom(200, run([]));
    assert.equal(completed.phase, "run");
    assert.equal(empty.phase, "run");
    if (completed.phase === "run") {
      assert.equal(completed.run.suggestions[0]?.canonical_field, "job_title");
      assert.equal(completed.run.suggestions[0]?.origin, "llm");
    }
    if (empty.phase === "run") assert.equal(empty.run.suggestions.length, 0);
  });

  it("distinguishes a missing run from an unknown import and a locked import", () => {
    assert.equal(
      assistSnapshotFrom(404, { detail: { code: "assist_not_found", message: "This import has no mapping assistance." } }).phase,
      "absent",
    );
    const missing = assistSnapshotFrom(404, { detail: { code: "import_not_found", message: "Import job does not exist." } });
    assert.equal(missing.phase, "error");
    const locked = assistSnapshotFrom(409, {
      detail: { code: "mapping_locked", message: "This import can no longer accept mapping assistance." },
    });
    assert.equal(locked.phase, "locked");
    const invalid = assistSnapshotFrom(200, { suggestions: [] });
    assert.equal(invalid.phase, "error");
  });
});

describe("proposal application", () => {
  const sheets = [
    sheet("Employees", "employee", ["employee_id", "badge"]),
    sheet("Department_Leadership", null, ["department", "job_title"]),
  ];

  it("copies a matching map into a draft and blocks an unassigned sheet", () => {
    const applied = representProposal(proposal(), sheets);
    assert.ok("decision" in applied);
    if ("decision" in applied) {
      assert.deepEqual(applied.decision, { disposition: "map", canonicalField: "job_title" });
    }
    const blocked = representProposal(
      proposal({ sheet_name: "Department_Leadership", source_field: "job_title" }),
      sheets,
    );
    assert.ok("blocked" in blocked);
    if ("blocked" in blocked) assert.match(blocked.blocked, /no classified entity/);
  });

  it("blocks an entity mismatch, an unknown disposition, and a missing column", () => {
    const mismatch = representProposal(proposal({ canonical_entity: "vendor" }), sheets);
    assert.ok("blocked" in mismatch);
    const unknown = representProposal(proposal({ disposition: "guess" }), sheets);
    assert.ok("blocked" in unknown);
    const missing = representProposal(proposal({ source_field: "missing" }), sheets);
    assert.ok("blocked" in missing);
  });

  it("represents a custom disposition without turning it into a map", () => {
    const custom = representProposal(
      proposal({ disposition: "custom", canonical_field: "employee_id", origin: null }),
      sheets,
    );
    assert.ok("decision" in custom);
    if ("decision" in custom) {
      assert.deepEqual(custom.decision, { disposition: "custom" });
      assert.match(custom.note, /custom/);
    }
  });

  it("requires an explicit replacement when a different draft already exists", () => {
    const applied = representProposal(proposal(), sheets);
    assert.ok("decision" in applied);
    if (!("decision" in applied)) return;
    assert.equal(sameDraft({ disposition: "custom" }, applied.decision), false);
    assert.equal(sameDraft({ disposition: "ignore" }, applied.decision), false);
    assert.equal(sameDraft({ disposition: "map", canonicalField: "email" }, applied.decision), false);
    assert.equal(sameDraft({ disposition: "map", canonicalField: "job_title" }, applied.decision), true);
    assert.equal(sameDraft(undefined, applied.decision), false);
  });

  it("adds an accepted field for the classified entity only", () => {
    const suggestion = proposal();
    const key = proposalKey(suggestion);
    const extended = withAssistFields([], "employee", [suggestion], { [key]: "accepted" });
    assert.deepEqual(extended, [{ entity: "employee", field: "job_title" }]);
    assert.deepEqual(withAssistFields([], "employee", [suggestion], { [key]: "rejected" }), []);
    assert.deepEqual(withAssistFields([], null, [suggestion], { [key]: "accepted" }), []);
    const leadership = proposal({ sheet_name: "Department_Leadership", canonical_entity: "employee" });
    assert.deepEqual(
      withAssistFields([], null, [leadership], { [proposalKey(leadership)]: "accepted" }),
      [],
    );
  });
});
