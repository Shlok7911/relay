import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";
import { commitOnce, generatePreview } from "@/lib/imports/plan-client";
import {
  canContinueToCommit,
  canGeneratePreview,
  commitButtonMode,
  importEntryPath,
  nextPreviewQuery,
  parseCommitSummary,
  parsePreviewPage,
  parsePreviewQuery,
  partitionIssues,
  planRecovery,
  previewSearch,
  resultLoadPlan,
  transformedDiffers,
  workflowGatesFrom,
  type ImportIssue,
  type PreviewRow,
} from "@/lib/imports/plan";

const JOB = "11111111-1111-4111-8111-111111111111";
const RESOLUTION = "22222222-2222-4222-8222-222222222222";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function summary(overrides: Record<string, unknown> = {}) {
  return {
    job_id: JOB,
    mapping_revision: 4,
    resolution_id: RESOLUTION,
    schema_version: "1.0.0",
    source_sha256: "abc",
    content_hash: "def",
    insert_count: 12,
    reject_count: 0,
    update_count: 0,
    unchanged_count: 0,
    blocking_count: 0,
    warning_count: 59,
    ready_to_commit: true,
    skipped_sheets: ["Notes"],
    entities: [
      { entity_type: "employee", count: 10 },
      { entity_type: "vendor", count: 2 },
    ],
    ...overrides,
  };
}

function previewPage(overrides: Record<string, unknown> = {}) {
  return {
    ...summary(),
    total: 1,
    limit: 50,
    offset: 0,
    rows: [],
    ...overrides,
  };
}

function commitSummary() {
  return {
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
}

describe("preview query and parsers", () => {
  it("keeps the backend page parameters and clamps the page size", () => {
    const query = parsePreviewQuery({
      sheet_name: "People",
      outcome: "warning",
      limit: "200",
      offset: "50",
    });
    assert.deepEqual(query, { sheet: "People", outcome: "warning", limit: 200, offset: 50 });
    assert.equal(previewSearch(query), "sheet_name=People&outcome=warning&limit=200&offset=50");
    assert.equal(parsePreviewQuery({ limit: "500", outcome: "upsert" }).limit, 200);
    assert.equal(parsePreviewQuery({ limit: "500", outcome: "upsert" }).outcome, "");
    assert.equal(parsePreviewQuery({ limit: "0", offset: "-4" }).limit, 50);
    assert.equal(parsePreviewQuery({ limit: "0", offset: "-4" }).offset, 0);
  });

  it("parses the preview page and commit summary without inventing counts", () => {
    const page = parsePreviewPage(previewPage({ rows: [] }));
    assert.ok(page);
    assert.equal(page?.insert_count, 12);
    assert.equal(page?.warning_count, 59);
    assert.equal(page?.entities[1]?.count, 2);
    assert.equal(parsePreviewPage({ ...previewPage(), ready_to_commit: "yes" }), null);
    const committed = parseCommitSummary(commitSummary());
    assert.equal(committed?.inserted_count, 12);
    assert.equal(committed?.imported_at, "2026-04-02T15:04:00.000Z");
  });

  it("moves the next page by the backend limit and offset", () => {
    const next = nextPreviewQuery({ sheet: "People", outcome: "error", limit: 50, offset: 0 }, 120);
    assert.deepEqual(next, { sheet: "People", outcome: "error", limit: 50, offset: 50 });
    assert.equal(nextPreviewQuery({ sheet: "", outcome: "", limit: 50, offset: 100 }, 120), null);
  });

  it("shows a transformed value only when it differs from the original", () => {
    assert.equal(transformedDiffers({ kind: "canonical", name: "employee_id", source_field: "Badge", raw: "E-1", value: "E-1" }), false);
    assert.equal(transformedDiffers({ kind: "custom", name: "nickname", source_field: "Nick", raw: "Ann ", value: "Ann" }), true);
  });

  it("keeps row issues with the row and leaves sheet issues listed once", () => {
    const row: PreviewRow = {
      sheet_name: "People",
      source_row: 2,
      entity_type: "employee",
      source_identifier: "E-1",
      proposed_action: "reject",
      row_outcome: "error",
      fields: [],
    };
    const rowIssue: ImportIssue = {
      severity: "error",
      sheet_name: "People",
      source_row: 2,
      field_name: "employee_id",
      code: "identifier_already_exists",
      target_entity: null,
      target_identifier: null,
      message: "Identifier exists",
      blocks_commit: true,
      origin: "ingestion",
    };
    const sheetIssue: ImportIssue = { ...rowIssue, source_row: null, field_name: null, code: "unmapped_required_field", message: "Required field missing" };
    const parts = partitionIssues([rowIssue, sheetIssue], [row]);
    assert.equal(parts.attached.get("People\n2")?.length, 1);
    assert.deepEqual(parts.listed.map((issue) => issue.code), ["unmapped_required_field"]);
  });
});

describe("preview generation and commit submission", () => {
  it("generates a preview with one POST and then GET", async () => {
    const calls: Array<{ method: string; url: string }> = [];
    const original = globalThis.fetch;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push({ method, url });
      if (method === "POST") return json(summary());
      if (url.includes("/preview?")) return json(previewPage());
      return json({ job_id: JOB, mapping_revision: 4, issues: [] });
    }) as typeof fetch;
    try {
      const lock = { held: false };
      const [first, second] = await Promise.all([generatePreview(JOB, lock), generatePreview(JOB, lock)]);
      assert.equal(calls.filter((call) => call.method === "POST").length, 1);
      assert.equal(calls[0]?.method, "POST");
      assert.match(calls[0]?.url ?? "", /\/preview$/);
      const read = calls.find((call) => call.method === "GET" && call.url.includes("/preview?"));
      assert.match(read?.url ?? "", /limit=50/);
      assert.match(read?.url ?? "", /offset=0/);
      assert.equal(calls.filter((call) => call.method === "POST" && call.url.endsWith("/commit")).length, 0);
      assert.equal(first.ok || second.ok, true);
      assert.equal(first.ok && second.ok, false);
    } finally {
      globalThis.fetch = original;
    }
  });

  it("posts a commit once and does not treat a blocked response as success", async () => {
    let posts = 0;
    let release = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const original = globalThis.fetch;
    globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") {
        posts += 1;
        await gate;
        return json(commitSummary());
      }
      return json({}, 500);
    }) as typeof fetch;
    try {
      const lock = { held: false };
      const first = commitOnce(JOB, lock);
      const second = commitOnce(JOB, lock);
      assert.equal(posts, 1);
      release();
      const [created, duplicate] = await Promise.all([first, second]);
      assert.equal(created.ok, true);
      if (created.ok) assert.equal(created.data.inserted_count, 12);
      assert.equal(duplicate.ok, false);
      if (!duplicate.ok) assert.equal(duplicate.code, "duplicate_submit");
    } finally {
      globalThis.fetch = original;
    }
  });

  it("loads the existing summary when the commit was already stored", async () => {
    const calls: string[] = [];
    const original = globalThis.fetch;
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push(init?.method ?? "GET");
      if (init?.method === "POST") {
        return json({ detail: { code: "already_committed", message: "This import has already been committed." } }, 409);
      }
      return json(commitSummary());
    }) as typeof fetch;
    try {
      const result = await commitOnce(JOB, { held: false });
      assert.deepEqual(calls, ["POST", "GET"]);
      assert.equal(result.ok, true);
      if (result.ok) assert.equal(result.data.status, "committed");
    } finally {
      globalThis.fetch = original;
    }
  });

  it("releases the lock after commit_in_progress so a later click can retry", async () => {
    let posts = 0;
    const original = globalThis.fetch;
    globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method !== "POST") return json({}, 500);
      posts += 1;
      return json({ detail: { code: "commit_in_progress", message: "Another import is already committing." } }, 409);
    }) as typeof fetch;
    try {
      const lock = { held: false };
      const first = await commitOnce(JOB, lock);
      assert.equal(first.ok, false);
      if (!first.ok) assert.equal(first.code, "commit_in_progress");
      assert.equal(lock.held, false);
      const second = await commitOnce(JOB, lock);
      assert.equal(second.ok, false);
      assert.equal(posts, 2);
    } finally {
      globalThis.fetch = original;
    }
  });

  it("keeps a blocked commit as a failure", async () => {
    const original = globalThis.fetch;
    globalThis.fetch = (async () =>
      json({ detail: { code: "preview_blocked", message: "The preview has blocking issues and was not imported." } }, 409)) as typeof fetch;
    try {
      const result = await commitOnce(JOB, { held: false });
      assert.equal(result.ok, false);
      if (!result.ok) assert.equal(result.code, "preview_blocked");
    } finally {
      globalThis.fetch = original;
    }
  });
});

describe("commit gates", () => {
  it("uses ready_to_commit rather than the presence of a preview", () => {
    const ready = summary();
    const blocked = summary({ ready_to_commit: false, blocking_count: 2, reject_count: 3 });
    assert.equal(canContinueToCommit("confirmed", ready), true);
    assert.equal(canContinueToCommit("confirmed", blocked), false);
    assert.equal(canContinueToCommit("committed", ready), false);
    assert.equal(canGeneratePreview("committed"), false);
    assert.equal(canGeneratePreview("confirmed"), true);
    assert.equal(resultLoadPlan("committed"), "commit-get");
    assert.equal(resultLoadPlan("confirmed"), "preview-get");
    assert.equal(importEntryPath(JOB, "committed"), `/imports/${JOB}/result`);
    assert.equal(importEntryPath(JOB, "confirmed"), `/imports/${JOB}/inspect`);
    assert.equal(commitButtonMode({ status: "confirmed", phase: "confirm", preview: blocked, failureCode: null }), "disabled");
    assert.equal(commitButtonMode({ status: "confirmed", phase: "confirm", preview: ready, failureCode: null }), "enabled");
    assert.equal(commitButtonMode({ status: "confirmed", phase: "committing", preview: ready, failureCode: null }), "disabled");
    assert.equal(commitButtonMode({ status: "committed", phase: "committed", preview: ready, failureCode: null }), "hidden");
    assert.equal(commitButtonMode({ status: "confirmed", phase: "confirm", preview: ready, failureCode: "commit_in_progress" }), "retry");
    assert.equal(commitButtonMode({ status: "confirmed", phase: "confirm", preview: ready, failureCode: "preview_stale" }), "disabled");
    assert.equal(commitButtonMode({ status: "confirmed", phase: "confirm", preview: ready, failureCode: "preview_required" }), "disabled");
    assert.equal(commitButtonMode({ status: "confirmed", phase: "confirm", preview: ready, failureCode: "preview_blocked" }), "disabled");
    assert.equal(workflowGatesFrom(true, { ready_to_commit: false }).readyToCommit, false);
    assert.match(planRecovery("preview_stale", JOB, "The preview does not match the current mapping.").body, /Reconfirming mappings invalidates/);
    assert.equal(planRecovery("preview_blocked", JOB, "Blocked.").retryCommit, false);
    assert.equal(planRecovery("commit_in_progress", JOB, "Another import is already committing.").retryCommit, true);
  });

  it("loads a committed result with GET and does not post from the page module", () => {
    const resultPage = readFileSync(fileURLToPath(new URL("../../app/imports/[jobId]/result/page.tsx", import.meta.url)), "utf8");
    const previewPage = readFileSync(fileURLToPath(new URL("../../app/imports/[jobId]/preview/page.tsx", import.meta.url)), "utf8");
    assert.match(resultPage, /resultLoadPlan/);
    assert.match(resultPage, /loadCommitSummary/);
    assert.doesNotMatch(resultPage, /commitOnce|generatePreview/);
    assert.match(previewPage, /loadPreviewPage/);
    assert.doesNotMatch(previewPage, /generatePreview|commitOnce/);
  });
});
