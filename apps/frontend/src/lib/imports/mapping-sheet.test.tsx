import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { AppRouterContext, type AppRouterInstance } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { MappingWorkspace } from "@/components/imports/mapping-workspace";
import { initialMappingSheet } from "@/lib/imports/mapping";
import type { ColumnProfile, ImportJob, SheetView, SuggestionList } from "@/lib/imports/types";

const JOB_ID = "11111111-1111-4111-8111-111111111111";

const router: AppRouterInstance = {
  back() {},
  forward() {},
  refresh() {},
  push() {},
  replace() {},
  prefetch() {},
  bfcacheId: "test",
};

function column(name: string): ColumnProfile {
  return {
    source_name: name,
    ordinal: 0,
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
  };
}

function sheet(name: string): SheetView {
  return {
    name,
    header_row: 0,
    row_count: 2,
    column_count: 1,
    classified_entity: "employee",
    classification_rank: 0.9,
    columns: [column("badge")],
    relationship_candidates: [],
  };
}

const job: ImportJob = {
  id: JOB_ID,
  status: "needs_review",
  filename: "people.xlsx",
  sha256: "abc",
  mapping_revision: 0,
  mapping_profile_id: null,
  allow_partial: false,
  sheet_count: 2,
  row_count: 4,
  column_count: 2,
  candidate_count: 0,
  created_at: "2026-01-01T00:00:00.000Z",
};

const suggestions: SuggestionList = { job_id: JOB_ID, suggestions: [] };

function renderWorkspace(initialSheet: string | null): string {
  return renderToStaticMarkup(
    <AppRouterContext.Provider value={router}>
      <MappingWorkspace
        job={job}
        sheets={[sheet("People"), sheet("Payroll")]}
        suggestions={suggestions}
        initialAssist={{ phase: "absent" }}
        initialSheet={initialSheet}
      />
    </AppRouterContext.Provider>,
  );
}

function selectedTab(html: string): string | null {
  const match = html.match(/aria-selected="true"[^>]*>[\s\S]*?<span[^>]*>([^<]+)<\/span>/);
  return match?.[1] ?? null;
}

describe("mapping sheet query", () => {
  it("selects a known sheet and otherwise keeps the first sheet", () => {
    assert.equal(initialMappingSheet(["People", "Payroll"], "Payroll"), "Payroll");
    assert.equal(initialMappingSheet(["People", "Payroll"], "Missing"), "People");
    assert.equal(initialMappingSheet(["People", "Payroll"], null), "People");
    assert.equal(selectedTab(renderWorkspace("Payroll")), "Payroll");
    assert.equal(selectedTab(renderWorkspace("Missing")), "People");
    assert.equal(selectedTab(renderWorkspace(null)), "People");
  });

  it("does not mark the mapping form dirty when the sheet is selected", () => {
    const html = renderWorkspace("Payroll");
    assert.equal(selectedTab(html), "Payroll");
    assert.match(html, /0 of 1 decided/);
    assert.doesNotMatch(html, /columns reviewed/);
    assert.match(html, /Unresolved/);
    assert.match(html, />2</);
  });
});
