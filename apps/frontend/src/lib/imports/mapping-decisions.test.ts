import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { pendingSuggestionCount, reviewMappings, withSuggestedDecisions } from "@/lib/imports/mapping";
import type { SheetView, Suggestion, SuggestionList } from "@/lib/imports/types";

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

function suggestion(sheetName: string, source: string, field: string | null, disposition = "map"): Suggestion {
  return {
    source_field: source,
    canonical_entity: field ? "employee" : null,
    canonical_field: field,
    confidence: 0.9,
    review_band: "high",
    explanation: [],
    transform: null,
    disposition,
  };
}

function list(suggestions: Array<[string, Suggestion[]]>): SuggestionList {
  return {
    job_id: "11111111-1111-4111-8111-111111111111",
    suggestions: suggestions.map(([sheet_name, items]) => ({ sheet_name, suggestions: items })),
  };
}

describe("suggested mapping decisions", () => {
  const sheets = [sheet("Employees", "employee", ["employee_id", "full_name", "badge"]), sheet("Notes", null, ["snack"])];

  it("fills every unambiguous canonical suggestion and leaves a column with no suggestion", () => {
    const suggestions = list([
      [
        "Employees",
        [
          suggestion("Employees", "employee_id", "employee_id"),
          suggestion("Employees", "full_name", "full_name"),
          suggestion("Employees", "badge", null, "custom"),
        ],
      ],
      ["Notes", [suggestion("Notes", "snack", "employee_id")]],
    ]);
    const decisions = withSuggestedDecisions(sheets, suggestions, {});
    const review = reviewMappings(sheets, decisions);
    assert.equal(review.mapped, 2);
    assert.equal(review.custom, 1);
    assert.equal(review.unresolved, 1);
    assert.equal(review.issues[0]?.sourceField, "snack");
    assert.equal(pendingSuggestionCount(sheets, suggestions, decisions), 0);
  });

  it("keeps the column named for the field and marks the other custom", () => {
    const suggestions = list([
      [
        "Employees",
        [suggestion("Employees", "employee_id", "employee_id"), suggestion("Employees", "manager_id", "employee_id")],
      ],
    ]);
    const employees = [sheet("Employees", "employee", ["employee_id", "manager_id"])];
    const decisions = withSuggestedDecisions(employees, suggestions, {});
    assert.deepEqual(decisions.Employees?.employee_id, { disposition: "map", canonicalField: "employee_id" });
    assert.deepEqual(decisions.Employees?.manager_id, { disposition: "custom" });
    assert.equal(reviewMappings(employees, decisions).unresolved, 0);
  });

  it("leaves a clash open when neither column is named for the field", () => {
    const suggestions = list([
      [
        "Employees",
        [suggestion("Employees", "badge", "employee_id"), suggestion("Employees", "manager_id", "employee_id")],
      ],
    ]);
    const employees = [sheet("Employees", "employee", ["badge", "manager_id"])];
    const decisions = withSuggestedDecisions(employees, suggestions, {});
    assert.equal(reviewMappings(employees, decisions).unresolved, 2);
  });

  it("keeps a decision that is already complete", () => {
    const suggestions = list([["Employees", [suggestion("Employees", "employee_id", "employee_id")]]]);
    const employees = [sheet("Employees", "employee", ["employee_id"])];
    const decisions = withSuggestedDecisions(employees, suggestions, {
      Employees: { employee_id: { disposition: "ignore" } },
    });
    assert.deepEqual(decisions.Employees?.employee_id, { disposition: "ignore" });
  });
});
