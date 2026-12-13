import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { AppRouterContext, type AppRouterInstance } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { CommitReview } from "@/components/imports/commit-review";
import type { CommitSummary, IssueList, PreviewPage } from "@/lib/imports/plan";
import type { ImportJob } from "@/lib/imports/types";
import { formatTimestamp } from "@/lib/overview/format";

const router: AppRouterInstance = {
  back() {},
  forward() {},
  refresh() {},
  push() {},
  replace() {},
  prefetch() {},
  bfcacheId: "test",
};

function render(node: React.ReactNode): string {
  return renderToStaticMarkup(<AppRouterContext.Provider value={router}>{node}</AppRouterContext.Provider>);
}

const JOB = "11111111-1111-4111-8111-111111111111";
const RESOLUTION = "22222222-2222-4222-8222-222222222222";

function job(status = "confirmed"): ImportJob {
  return {
    id: JOB,
    status,
    filename: "people.xlsx",
    sha256: "abc",
    mapping_revision: 4,
    mapping_profile_id: RESOLUTION,
    allow_partial: true,
    sheet_count: 2,
    row_count: 12,
    column_count: 3,
    candidate_count: 0,
    created_at: "2026-01-01T00:00:00.000Z",
  };
}

function preview(ready: boolean): PreviewPage {
  return {
    job_id: JOB,
    mapping_revision: 4,
    resolution_id: RESOLUTION,
    schema_version: "1.0.0",
    source_sha256: "abc",
    content_hash: "def",
    insert_count: 12,
    reject_count: ready ? 0 : 3,
    update_count: 0,
    unchanged_count: 0,
    blocking_count: ready ? 0 : 2,
    warning_count: 59,
    ready_to_commit: ready,
    skipped_sheets: ["Notes"],
    entities: [{ entity_type: "employee", count: 12 }],
    total: 12,
    limit: 50,
    offset: 0,
    rows: [],
  };
}

const issues: IssueList = {
  job_id: JOB,
  mapping_revision: 4,
  issues: [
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
  ],
};

const committed: CommitSummary = {
  job_id: JOB,
  status: "committed",
  mapping_revision: 4,
  schema_version: "1.0.0",
  inserted_count: 12,
  entities: [{ entity_type: "employee", count: 12 }],
  warning_count: 59,
  skipped_sheets: ["Notes"],
  imported_at: "2026-04-02T15:04:00.000Z",
};

describe("commit review", () => {
  it("confirms from the current preview and stays disabled until ready_to_commit", () => {
    const blocked = render(
      <CommitReview job={job()} preview={{ ok: true, data: preview(false) }} issues={{ ok: true, data: issues }} committed={null} />,
    );
    assert.match(blocked, /Records to insert/);
    assert.match(blocked, />12</);
    assert.match(blocked, /Employee/);
    assert.match(blocked, /Notes/);
    assert.match(blocked, />59</);
    assert.match(blocked, /Mapping revision/);
    assert.match(blocked, /does not update existing identifiers/);
    assert.match(blocked, /one transaction/);
    assert.match(blocked, /does not enable a partial commit/);
    assert.match(blocked, /identifier_already_exists/);
    assert.match(blocked.replace(/ class="[^"]*"/g, ""), /<button[^>]*disabled[^>]*>Commit import/);
    assert.equal(blocked.includes("Import committed"), false);

    const ready = render(
      <CommitReview job={job()} preview={{ ok: true, data: preview(true) }} issues={{ ok: true, data: { ...issues, issues: [] } }} committed={null} />,
    );
    assert.match(ready, />Commit import<\/button>/);
    assert.doesNotMatch(ready.replace(/ class="[^"]*"/g, ""), /<button[^>]*disabled/);
    assert.equal(ready.includes("Import committed"), false);
  });

  it("renders the commit summary and hides another commit action", () => {
    const html = render(
      <CommitReview job={job("committed")} preview={null} issues={null} committed={{ ok: true, data: committed }} />,
    );
    assert.match(html, /Import committed/);
    assert.match(html, /Records inserted/);
    assert.match(html, />12</);
    assert.match(html, /1\.0\.0/);
    assert.match(html, new RegExp(formatTimestamp(committed.imported_at ?? "")));
    assert.match(html, /Notes/);
    assert.equal(html.includes(">Commit import</button>"), false);
    assert.equal(html.includes(">Try commit again</button>"), false);
  });

  it("shows the recovery for a stale, missing, or blocked preview without claiming success", () => {
    const stale = render(
      <CommitReview
        job={job()}
        preview={{ ok: false, status: 409, code: "preview_stale", message: "The preview does not match the current mapping." }}
        issues={null}
        committed={null}
      />,
    );
    assert.match(stale, /This preview is out of date/);
    assert.match(stale, /Regenerate preview/);
    assert.equal(stale.includes("Import committed"), false);

    const required = render(
      <CommitReview
        job={job()}
        preview={{ ok: false, status: 409, code: "preview_required", message: "Generate a preview before committing this import." }}
        issues={null}
        committed={null}
      />,
    );
    assert.match(required, /A preview is required/);
    assert.match(required, /Go to preview/);
    assert.equal(required.includes("Import committed"), false);

    const blocked = render(
      <CommitReview
        job={job()}
        preview={{ ok: false, status: 409, code: "preview_blocked", message: "The preview has blocking issues and was not imported." }}
        issues={null}
        committed={null}
      />,
    );
    assert.match(blocked, /Commit is blocked/);
    assert.match(blocked, /was not retried/);
    assert.equal(blocked.includes("Import committed"), false);
  });

  it("lets a commit_in_progress failure be retried on purpose and keeps a locked job read-only", () => {
    const retry = render(
      <CommitReview
        job={job()}
        preview={{ ok: true, data: preview(true) }}
        issues={{ ok: true, data: { ...issues, issues: [] } }}
        committed={null}
        initialFailure={{ ok: false, status: 409, code: "commit_in_progress", message: "Another import is already committing." }}
      />,
    );
    assert.match(retry, /Another import is committing/);
    assert.match(retry, />Try commit again<\/button>/);
    assert.doesNotMatch(retry.replace(/ class="[^"]*"/g, ""), /<button[^>]*disabled/);
    assert.equal(retry.includes("Import committed"), false);

    const locked = render(
      <CommitReview job={job("committing")} preview={{ ok: true, data: preview(true) }} issues={{ ok: true, data: { ...issues, issues: [] } }} committed={null} />,
    );
    assert.match(locked, /already being committed/);
    assert.match(locked, /Refresh status/);
    assert.match(locked.replace(/ class="[^"]*"/g, ""), /<button[^>]*disabled/);
    assert.equal(locked.includes("Import committed"), false);
  });

  it("does not present a failed commit load as a successful import", () => {
    const html = render(
      <CommitReview
        job={job("committed")}
        preview={null}
        issues={null}
        committed={{ ok: false, status: 404, code: "import_not_found", message: "Import job does not exist." }}
      />,
    );
    assert.match(html, /Import not found/);
    assert.equal(html.includes("Import committed"), false);
    assert.equal(html.includes(">Commit import</button>"), false);
  });
});
