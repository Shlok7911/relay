import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { AppRouterContext, type AppRouterInstance } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { PreviewReview } from "@/components/imports/preview-review";
import type { IssueList, PreviewPage } from "@/lib/imports/plan";
import type { ImportJob } from "@/lib/imports/types";

const JOB = "11111111-1111-4111-8111-111111111111";
const RESOLUTION = "22222222-2222-4222-8222-222222222222";

const router: AppRouterInstance = {
  back() {},
  forward() {},
  refresh() {},
  push() {},
  replace() {},
  prefetch() {},
  bfcacheId: "test",
};

function job(status = "confirmed"): ImportJob {
  return {
    id: JOB,
    status,
    filename: "people.xlsx",
    sha256: "abc",
    mapping_revision: 4,
    mapping_profile_id: RESOLUTION,
    allow_partial: false,
    sheet_count: 2,
    row_count: 12,
    column_count: 3,
    candidate_count: 0,
    created_at: "2026-01-01T00:00:00.000Z",
  };
}

function page(overrides: Partial<PreviewPage> = {}): PreviewPage {
  return {
    job_id: JOB,
    mapping_revision: 4,
    resolution_id: RESOLUTION,
    schema_version: "1.0.0",
    source_sha256: "abc",
    content_hash: "def",
    insert_count: 12,
    reject_count: 3,
    update_count: 0,
    unchanged_count: 0,
    blocking_count: 2,
    warning_count: 59,
    ready_to_commit: false,
    skipped_sheets: ["Notes"],
    entities: [
      { entity_type: "employee", count: 10 },
      { entity_type: "vendor", count: 2 },
    ],
    total: 1,
    limit: 50,
    offset: 0,
    rows: [
      {
        sheet_name: "People",
        source_row: 2,
        entity_type: "employee",
        source_identifier: "E-1",
        proposed_action: "reject",
        row_outcome: "error",
        fields: [
          { kind: "canonical", name: "employee_id", source_field: "Badge", raw: "E-1", value: "E-1" },
          { kind: "custom", name: "nickname", source_field: "Nick", raw: "Ann ", value: "Ann" },
        ],
      },
    ],
    ...overrides,
  };
}

const issues: IssueList = {
  job_id: JOB,
  mapping_revision: 4,
  issues: [
    {
      severity: "error",
      sheet_name: "People",
      source_row: null,
      field_name: "employee_id",
      code: "unmapped_required_field",
      target_entity: null,
      target_identifier: null,
      message: "Required field employee_id is not mapped on sheet People.",
      blocks_commit: true,
      origin: "ingestion",
    },
    {
      severity: "error",
      sheet_name: "People",
      source_row: 2,
      field_name: "employee_id",
      code: "identifier_already_exists",
      target_entity: "employee",
      target_identifier: "E-1",
      message: "Identifier exists",
      blocks_commit: true,
      origin: "ingestion",
    },
    {
      severity: "warning",
      sheet_name: "People",
      source_row: 8,
      field_name: "manager_id",
      code: "manager_level_inversion",
      target_entity: null,
      target_identifier: null,
      message: "Manager level is inverted.",
      blocks_commit: false,
      origin: "relationship_resolution",
    },
    {
      severity: "warning",
      sheet_name: "Notes",
      source_row: null,
      field_name: null,
      code: "sheet_skipped",
      target_entity: null,
      target_identifier: null,
      message: "Sheet Notes is not imported as an operational entity.",
      blocks_commit: false,
      origin: "ingestion",
    },
  ],
};

function render(node: React.ReactNode): string {
  return renderToStaticMarkup(<AppRouterContext.Provider value={router}>{node}</AppRouterContext.Provider>);
}

describe("preview review", () => {
  it("shows the returned counts, entities, fields, skipped sheets, and blocking state", () => {
    const html = render(
      <PreviewReview job={job()} query={{ sheet: "", outcome: "", limit: 50, offset: 0 }} preview={{ ok: true, data: page() }} issues={{ ok: true, data: issues }} sheetNames={["People", "Notes"]} />,
    );
    assert.match(html, /Records to insert/);
    assert.match(html, />12</);
    assert.match(html, /Rejected records/);
    assert.match(html, />3</);
    assert.match(html, /Blocking errors/);
    assert.match(html, />2</);
    assert.match(html, /Warnings/);
    assert.match(html, />59</);
    assert.match(html, /Employee/);
    assert.match(html, />10</);
    assert.match(html, /Vendor/);
    assert.match(html, />2</);
    assert.match(html, /Canonical/);
    assert.match(html, /Custom/);
    assert.match(html, /Ann /);
    assert.match(html, />Ann</);
    assert.match(html, /Differs from the original value/);
    assert.match(html, /Notes/);
    assert.match(html, /left out of the import/);
    assert.match(html, /Ready to commit/);
    assert.match(html, />No</);
    assert.match(html, /No operational data has been written yet/);
    assert.match(html, /does not update existing records/);
    assert.equal(html.includes(`/imports/${JOB}/result`), false);
    assert.match(html, /disabled[\s\S]*Continue to commit|Continue to commit/);
    const blocking = html.indexOf(">Blocking error details<");
    const warnings = html.indexOf(">Warning details<");
    assert.ok(blocking !== -1 && warnings > blocking);
    assert.ok(html.slice(blocking, warnings).includes("unmapped_required_field"));
    assert.equal(html.slice(blocking, warnings).includes("identifier_already_exists"), false);
    assert.equal(html.slice(blocking, warnings).includes("manager_level_inversion"), false);
    assert.ok(html.indexOf("manager_level_inversion") > warnings);
    assert.match(html, /Identifier exists/);
    assert.match(html, /name="sheet_name"/);
    assert.match(html, /name="outcome"/);
    assert.match(html, /value="200"/);
  });

  it("paginates with the backend limit and offset and keeps the active filters", () => {
    const html = render(
      <PreviewReview
        job={job()}
        query={{ sheet: "People", outcome: "warning", limit: 50, offset: 0 }}
        preview={{ ok: true, data: page({ total: 120, ready_to_commit: true, blocking_count: 0, reject_count: 0, rows: page().rows }) }}
        issues={{ ok: true, data: { ...issues, issues: issues.issues.filter((issue) => !issue.blocks_commit) } }}
        sheetNames={["People"]}
      />,
    );
    assert.match(html, new RegExp(`/imports/${JOB}/preview\\?sheet_name=People&amp;outcome=warning&amp;limit=50&amp;offset=50`));
    assert.match(html, /Showing 1–1 of 120/);
    assert.match(html, new RegExp(`href="/imports/${JOB}/result"`));
    assert.match(html, /Continue to commit/);
  });

  it("distinguishes an empty preview from filters with no rows", () => {
    const empty = render(
      <PreviewReview job={job()} query={{ sheet: "", outcome: "", limit: 50, offset: 0 }} preview={{ ok: true, data: page({ rows: [], total: 0, insert_count: 0, entities: [] }) }} issues={{ ok: true, data: { job_id: JOB, mapping_revision: 4, issues: [] } }} sheetNames={[]} />,
    );
    assert.match(empty, /This preview has no rows/);
    const missed = render(
      <PreviewReview job={job()} query={{ sheet: "People", outcome: "error", limit: 50, offset: 0 }} preview={{ ok: true, data: page({ rows: [], total: 0 }) }} issues={{ ok: true, data: { job_id: JOB, mapping_revision: 4, issues: [] } }} sheetNames={["People"]} />,
    );
    assert.match(missed, /No rows match these filters/);
  });

  it("offers generate for a missing preview and refuses it after commit", () => {
    const missing = render(
      <PreviewReview
        job={job()}
        query={{ sheet: "", outcome: "", limit: 50, offset: 0 }}
        preview={{ ok: false, status: 404, code: "preview_not_found", message: "This import has no current preview." }}
        issues={{ ok: true, data: { job_id: JOB, mapping_revision: 4, issues: [] } }}
        sheetNames={[]}
      />,
    );
    assert.match(missing, /Generate preview/);
    assert.match(missing, /No current preview/);
    const committed = render(
      <PreviewReview
        job={job("committed")}
        query={{ sheet: "", outcome: "", limit: 50, offset: 0 }}
        preview={{ ok: false, status: 404, code: "preview_not_found", message: "This import has no current preview." }}
        issues={{ ok: true, data: { job_id: JOB, mapping_revision: 4, issues: [] } }}
        sheetNames={[]}
      />,
    );
    assert.equal(committed.includes("Generate preview"), false);
    assert.match(committed, /This import is locked|No current preview/);
  });

  it("sends an unresolved import back to relationships", () => {
    const html = render(
      <PreviewReview
        job={job()}
        query={{ sheet: "", outcome: "", limit: 50, offset: 0 }}
        preview={{ ok: false, status: 404, code: "relationships_not_resolved", message: "Relationships have not been resolved for the current mapping revision." }}
        issues={{ ok: false, status: 404, code: "relationships_not_resolved", message: "Relationships have not been resolved for the current mapping revision." }}
        sheetNames={[]}
      />,
    );
    assert.match(html, /Back to relationships/);
    assert.equal(html.includes("Generate preview"), false);
  });
});
