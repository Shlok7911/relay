import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { AppRouterContext, type AppRouterInstance } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { PathnameContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { JobSteps } from "@/components/imports/job-steps";
import type { WorkflowGates } from "@/lib/imports/plan";
import type { ImportJob } from "@/lib/imports/types";
import { importSteps } from "@/lib/imports/workflow";

const JOB = "11111111-1111-4111-8111-111111111111";

const router: AppRouterInstance = {
  back() {},
  forward() {},
  refresh() {},
  push() {},
  replace() {},
  prefetch() {},
  bfcacheId: "test",
};

function job(status: string): ImportJob {
  return {
    id: JOB,
    status,
    filename: "people.xlsx",
    sha256: "abc",
    mapping_revision: status === "needs_review" ? 0 : 4,
    mapping_profile_id: null,
    allow_partial: false,
    sheet_count: 1,
    row_count: 1,
    column_count: 1,
    candidate_count: 0,
    created_at: "2026-01-01T00:00:00.000Z",
  };
}

const closed: WorkflowGates = { relationshipsResolved: false, previewExists: false, readyToCommit: false };
const resolved: WorkflowGates = { relationshipsResolved: true, previewExists: false, readyToCommit: false };
const ready: WorkflowGates = { relationshipsResolved: true, previewExists: true, readyToCommit: true };
const blocked: WorkflowGates = { relationshipsResolved: true, previewExists: true, readyToCommit: false };

function hrefs(status: string, gates: WorkflowGates, pathname: string) {
  return Object.fromEntries(importSteps(job(status), gates, pathname).map((step) => [step.id, step.href]));
}

function render(status: string, gates: WorkflowGates, pathname: string): string {
  return renderToStaticMarkup(
    <AppRouterContext.Provider value={router}>
      <PathnameContext.Provider value={pathname}>
        <JobSteps job={job(status)} gates={gates} />
      </PathnameContext.Provider>
    </AppRouterContext.Provider>,
  );
}

describe("import workflow steps", () => {
  it("keeps inspect, map, and relationships available on their existing rules", () => {
    const editing = hrefs("needs_review", closed, `/imports/${JOB}/mapping`);
    assert.equal(editing.inspect, `/imports/${JOB}/inspect`);
    assert.equal(editing.map, `/imports/${JOB}/mapping`);
    assert.equal(editing.relationships, null);
    assert.equal(editing.preview, null);
    assert.equal(editing.commit, null);

    const confirmed = hrefs("confirmed", closed, `/imports/${JOB}/relationships`);
    assert.equal(confirmed.relationships, `/imports/${JOB}/relationships`);
    assert.equal(confirmed.inspect, `/imports/${JOB}/inspect`);
    assert.equal(confirmed.map, `/imports/${JOB}/mapping`);
  });

  it("unlocks preview only after relationship resolution and commit only for a ready preview", () => {
    const beforeResolution = hrefs("confirmed", closed, `/imports/${JOB}/relationships`);
    assert.equal(beforeResolution.preview, null);
    assert.equal(beforeResolution.commit, null);

    const afterResolution = hrefs("confirmed", resolved, `/imports/${JOB}/preview`);
    assert.equal(afterResolution.preview, `/imports/${JOB}/preview`);
    assert.equal(afterResolution.commit, null);

    const blockedPreview = hrefs("confirmed", blocked, `/imports/${JOB}/preview`);
    assert.equal(blockedPreview.preview, `/imports/${JOB}/preview`);
    assert.equal(blockedPreview.commit, null);

    const clean = hrefs("confirmed", ready, `/imports/${JOB}/result`);
    assert.equal(clean.preview, `/imports/${JOB}/preview`);
    assert.equal(clean.commit, `/imports/${JOB}/result`);
  });

  it("opens a committed job on the result step without dropping earlier steps", () => {
    const steps = hrefs("committed", ready, `/imports/${JOB}/result`);
    assert.equal(steps.inspect, `/imports/${JOB}/inspect`);
    assert.equal(steps.map, `/imports/${JOB}/mapping`);
    assert.equal(steps.relationships, `/imports/${JOB}/relationships`);
    assert.equal(steps.preview, `/imports/${JOB}/preview`);
    assert.equal(steps.commit, `/imports/${JOB}/result`);
    const html = render("committed", ready, `/imports/${JOB}/result`);
    assert.match(html, new RegExp(`href="/imports/${JOB}/result"`));
    assert.match(html, /Commit/);
    assert.match(html, /Inspect/);
    assert.match(html, /Map/);
    assert.match(html, /Relationships/);
  });

  it("renders an unresolved preview step as unavailable", () => {
    const html = render("confirmed", closed, `/imports/${JOB}/inspect`);
    assert.match(html, /Preview[\s\S]*Unavailable/);
    assert.match(html, /Commit[\s\S]*Unavailable/);
    assert.match(html, new RegExp(`href="/imports/${JOB}/inspect"`));
    assert.match(html, new RegExp(`href="/imports/${JOB}/mapping"`));
    assert.match(html, new RegExp(`href="/imports/${JOB}/relationships"`));
  });
});
