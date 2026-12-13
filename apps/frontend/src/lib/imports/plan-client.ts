import { detailFromBody, networkFailure, type RelayFailure } from "@/lib/api/errors";
import {
  defaultPreviewQuery,
  duplicateSubmit,
  parseCommitSummary,
  parseIssueList,
  parsePreviewPage,
  parsePreviewSummary,
  previewApiPath,
  type CommitSummary,
  type IssueList,
  type PlanResult,
  type PreviewPage,
  type PreviewSummary,
  type SubmitLock,
} from "@/lib/imports/plan";

export type GeneratedPreview = {
  ok: true;
  data: PreviewPage;
  issues: PlanResult<IssueList>;
};

const PREVIEW_INVALID = "The preview was not recognised.";
const ISSUES_INVALID = "The issue list was not recognised.";
const COMMIT_INVALID = "The commit summary was not recognised.";

export async function generatePreview(jobId: string, lock: SubmitLock): Promise<GeneratedPreview | RelayFailure> {
  if (lock.held) return duplicateSubmit("A preview is already being generated.");
  lock.held = true;
  const posted = await postPreview(jobId);
  if (!posted.ok) {
    lock.held = false;
    return posted;
  }
  const [page, issues] = await Promise.all([fetchPreview(jobId), fetchIssues(jobId)]);
  if (!page.ok) {
    lock.held = false;
    return page;
  }
  return { ok: true, data: page.data, issues };
}

export async function commitOnce(jobId: string, lock: SubmitLock): Promise<PlanResult<CommitSummary>> {
  if (lock.held) return duplicateSubmit("This commit is already being submitted.");
  lock.held = true;
  const posted = await postCommit(jobId);
  if (!posted.ok && posted.code === "already_committed") {
    const existing = await fetchCommit(jobId);
    if (!existing.ok) lock.held = false;
    return existing;
  }
  if (!posted.ok) lock.held = false;
  return posted;
}

export function fetchPreview(jobId: string): Promise<PlanResult<PreviewPage>> {
  return requestJson(`/api/relay/${previewApiPath(jobId, defaultPreviewQuery())}`, "GET", parsePreviewPage, PREVIEW_INVALID);
}

export function fetchIssues(jobId: string): Promise<PlanResult<IssueList>> {
  return requestJson(`/api/relay/imports/${encodeURIComponent(jobId)}/issues`, "GET", parseIssueList, ISSUES_INVALID);
}

export function fetchCommit(jobId: string): Promise<PlanResult<CommitSummary>> {
  return requestJson(`/api/relay/imports/${encodeURIComponent(jobId)}/commit`, "GET", parseCommitSummary, COMMIT_INVALID);
}

function postPreview(jobId: string): Promise<PlanResult<PreviewSummary>> {
  return requestJson(`/api/relay/imports/${encodeURIComponent(jobId)}/preview`, "POST", parsePreviewSummary, PREVIEW_INVALID);
}

function postCommit(jobId: string): Promise<PlanResult<CommitSummary>> {
  return requestJson(`/api/relay/imports/${encodeURIComponent(jobId)}/commit`, "POST", parseCommitSummary, COMMIT_INVALID);
}

async function requestJson<T>(
  path: string,
  method: "GET" | "POST",
  parse: (value: unknown) => T | null,
  invalidMessage: string,
): Promise<PlanResult<T>> {
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(120_000),
    });
  } catch (error) {
    return networkFailure(error);
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) {
    const detail = detailFromBody(body);
    return {
      ok: false,
      status: response.status,
      code: detail?.code ?? "request_failed",
      message: detail?.message ?? "The request could not be completed.",
    };
  }
  const data = parse(body);
  if (!data) return { ok: false, status: response.status, code: "invalid_response", message: invalidMessage };
  return { ok: true, data };
}
