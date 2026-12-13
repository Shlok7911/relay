import { networkFailure, readRelayFailure, type RelayFailure } from "@/lib/api/errors";
import { configFailure, readRelayConfig } from "@/lib/api/relay";
import { assistSnapshotFrom, type AssistSnapshot } from "@/lib/imports/assist";
import { mappingMode } from "@/lib/imports/mapping";
import {
  parseCommitSummary,
  parseIssueList,
  parsePreviewPage,
  previewApiPath,
  workflowGatesFrom,
  type CommitSummary,
  type IssueList,
  type PlanResult,
  type PreviewPage,
  type PreviewQuery,
  type WorkflowGates,
} from "@/lib/imports/plan";
import { parseImportJob, parseMappingProfiles, parseSheetList, parseSuggestionList } from "@/lib/imports/parse";
import { parseRelationshipDefinitionList, parseRelationshipSummary, type RelationshipDefinitionList } from "@/lib/imports/relationships";
import type { ImportJob, MappingProfile, SheetList, SuggestionList } from "@/lib/imports/types";

export type Loaded<T> = { ok: true; data: T } | RelayFailure;

export async function loadMappingProfiles(): Promise<Loaded<MappingProfile[]>> {
  return loadJson("mapping-profiles", parseMappingProfiles, "The profile list was not recognised.");
}

const JOB_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export async function loadImportJob(jobId: string): Promise<Loaded<ImportJob>> {
  if (!JOB_ID.test(jobId)) return missingJob();
  return loadJson(`imports/${encodeURIComponent(jobId)}`, parseImportJob, "The import job was not recognised.");
}

export async function loadImportSheets(jobId: string): Promise<Loaded<SheetList>> {
  if (!JOB_ID.test(jobId)) return missingJob();
  return loadJson(
    `imports/${encodeURIComponent(jobId)}/sheets`,
    parseSheetList,
    "The sheet list was not recognised.",
  );
}

export async function loadMappingAssist(jobId: string): Promise<AssistSnapshot> {
  if (!JOB_ID.test(jobId)) {
    return { phase: "error", code: "import_not_found", message: "Import job does not exist." };
  }
  const config = await readRelayConfig();
  if (!config.ok) {
    const failure = configFailure(config);
    return { phase: "error", code: failure.code, message: failure.message };
  }
  let response: Response;
  try {
    response = await fetch(`${config.base}/api/v1/imports/${encodeURIComponent(jobId)}/mapping-assist`, {
      headers: {
        Accept: "application/json",
        "X-Workspace-Id": config.workspaceId,
      },
      cache: "no-store",
      signal: AbortSignal.timeout(60_000),
    });
  } catch (error) {
    const failure = networkFailure(error);
    return { phase: "error", code: failure.code, message: failure.message };
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  return assistSnapshotFrom(response.status, body);
}

export async function loadRelationshipDefinitions(jobId: string): Promise<Loaded<RelationshipDefinitionList>> {
  if (!JOB_ID.test(jobId)) return missingJob();
  return loadJson(
    `imports/${encodeURIComponent(jobId)}/relationship-definitions`,
    parseRelationshipDefinitionList,
    "The relationship definitions were not recognised.",
  );
}

export async function loadPreviewPage(jobId: string, query: PreviewQuery): Promise<PlanResult<PreviewPage>> {
  if (!JOB_ID.test(jobId)) return missingJob();
  return loadJson(previewApiPath(jobId, query), parsePreviewPage, "The preview was not recognised.");
}

export async function loadImportIssues(jobId: string): Promise<PlanResult<IssueList>> {
  if (!JOB_ID.test(jobId)) return missingJob();
  return loadJson(
    `imports/${encodeURIComponent(jobId)}/issues`,
    parseIssueList,
    "The issue list was not recognised.",
  );
}

export async function loadCommitSummary(jobId: string): Promise<PlanResult<CommitSummary>> {
  if (!JOB_ID.test(jobId)) return missingJob();
  return loadJson(
    `imports/${encodeURIComponent(jobId)}/commit`,
    parseCommitSummary,
    "The commit summary was not recognised.",
  );
}

export async function loadWorkflowGates(jobId: string, status: string): Promise<WorkflowGates> {
  const mode = mappingMode(status);
  if (!JOB_ID.test(jobId) || mode === "edit" || mode === "unavailable") return workflowGatesFrom(false, null);
  const [relationships, preview] = await Promise.all([
    loadJson(
      `imports/${encodeURIComponent(jobId)}/relationships`,
      parseRelationshipSummary,
      "The resolution summary was not recognised.",
    ),
    loadJson(
      previewApiPath(jobId, { sheet: "", outcome: "", limit: 1, offset: 0 }),
      parsePreviewPage,
      "The preview was not recognised.",
    ),
  ]);
  return workflowGatesFrom(relationships.ok, preview.ok ? preview.data : null);
}

export async function loadImportSuggestions(jobId: string): Promise<Loaded<SuggestionList>> {
  if (!JOB_ID.test(jobId)) return missingJob();
  return loadJson(
    `imports/${encodeURIComponent(jobId)}/suggestions`,
    parseSuggestionList,
    "The mapping suggestions were not recognised.",
  );
}

function missingJob(): RelayFailure {
  return { ok: false, status: 404, code: "import_not_found", message: "Import job does not exist." };
}

async function loadJson<T>(path: string, parse: (value: unknown) => T | null, invalidMessage: string): Promise<Loaded<T>> {
  const config = await readRelayConfig();
  if (!config.ok) return configFailure(config);
  let response: Response;
  try {
    response = await fetch(`${config.base}/api/v1/${path}`, {
      headers: {
        Accept: "application/json",
        "X-Workspace-Id": config.workspaceId,
      },
      cache: "no-store",
      signal: AbortSignal.timeout(60_000),
    });
  } catch (error) {
    return networkFailure(error);
  }
  if (!response.ok) return readRelayFailure(response);
  try {
    const body: unknown = await response.json();
    const data = parse(body);
    if (!data) return { ok: false, status: response.status, code: "invalid_response", message: invalidMessage };
    return { ok: true, data };
  } catch {
    return { ok: false, status: response.status, code: "invalid_response", message: invalidMessage };
  }
}
