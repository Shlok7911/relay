import type { RelayFailure } from "@/lib/api/errors";

export type PlanResult<T> = { ok: true; data: T } | RelayFailure;

export type EntityCount = {
  entity_type: string;
  count: number;
};

export type PreviewField = {
  kind: string;
  name: string;
  source_field: string;
  raw: string;
  value: unknown;
};

export type PreviewRow = {
  sheet_name: string;
  source_row: number;
  entity_type: string | null;
  source_identifier: string | null;
  proposed_action: string;
  row_outcome: string;
  fields: PreviewField[];
};

export type PreviewSummary = {
  job_id: string;
  mapping_revision: number;
  resolution_id: string;
  schema_version: string;
  source_sha256: string;
  content_hash: string;
  insert_count: number;
  reject_count: number;
  update_count: number;
  unchanged_count: number;
  blocking_count: number;
  warning_count: number;
  ready_to_commit: boolean;
  skipped_sheets: string[];
  entities: EntityCount[];
};

export type PreviewPage = PreviewSummary & {
  total: number;
  limit: number;
  offset: number;
  rows: PreviewRow[];
};

export type ImportIssue = {
  severity: string;
  sheet_name: string | null;
  source_row: number | null;
  field_name: string | null;
  code: string;
  target_entity: string | null;
  target_identifier: string | null;
  message: string;
  blocks_commit: boolean;
  origin: string;
};

export type IssueList = {
  job_id: string;
  mapping_revision: number | null;
  issues: ImportIssue[];
};

export type CommitSummary = {
  job_id: string;
  status: string;
  mapping_revision: number;
  schema_version: string;
  inserted_count: number;
  entities: EntityCount[];
  warning_count: number;
  skipped_sheets: string[];
  imported_at: string | null;
};

export type PreviewOutcome = "" | "valid" | "warning" | "error";

export type PreviewQuery = {
  sheet: string;
  outcome: PreviewOutcome;
  limit: number;
  offset: number;
};

export type PreviewQueryInput = {
  sheet_name?: string | string[];
  outcome?: string | string[];
  limit?: string | string[];
  offset?: string | string[];
};

export type WorkflowGates = {
  relationshipsResolved: boolean;
  previewExists: boolean;
  readyToCommit: boolean;
};

export type SubmitLock = {
  held: boolean;
};

export type PlanRecovery = {
  title: string;
  body: string;
  href: string | null;
  hrefLabel: string | null;
  offerGenerate: boolean;
  retryCommit: boolean;
};

export type CommitButtonMode = "hidden" | "disabled" | "enabled" | "retry";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export const PREVIEW_PAGE_SIZE = 50;
export const PREVIEW_PAGE_MAX = 200;

export function defaultPreviewQuery(): PreviewQuery {
  return { sheet: "", outcome: "", limit: PREVIEW_PAGE_SIZE, offset: 0 };
}

export function parsePreviewQuery(input: PreviewQueryInput): PreviewQuery {
  const sheet = scalar(input.sheet_name).trim();
  const outcomeRaw = scalar(input.outcome).trim();
  const outcome: PreviewOutcome =
    outcomeRaw === "valid" || outcomeRaw === "warning" || outcomeRaw === "error" ? outcomeRaw : "";
  const limitRaw = Number(scalar(input.limit));
  const limit = Number.isInteger(limitRaw) && limitRaw >= 1 ? Math.min(limitRaw, PREVIEW_PAGE_MAX) : PREVIEW_PAGE_SIZE;
  const offsetRaw = Number(scalar(input.offset));
  const offset = Number.isInteger(offsetRaw) && offsetRaw >= 0 ? offsetRaw : 0;
  return { sheet, outcome, limit, offset };
}

/** Query string for GET /preview. Names match the backend parameters. */
export function previewSearch(query: PreviewQuery): string {
  const params = new URLSearchParams();
  if (query.sheet) params.set("sheet_name", query.sheet);
  if (query.outcome) params.set("outcome", query.outcome);
  params.set("limit", String(query.limit));
  params.set("offset", String(query.offset));
  return params.toString();
}

export function previewPath(jobId: string, query: PreviewQuery): string {
  return `/imports/${jobId}/preview?${previewSearch(query)}`;
}

export function previewApiPath(jobId: string, query: PreviewQuery): string {
  return `imports/${encodeURIComponent(jobId)}/preview?${previewSearch(query)}`;
}

export function nextPreviewQuery(query: PreviewQuery, total: number): PreviewQuery | null {
  if (query.offset + query.limit >= total) return null;
  return { ...query, offset: query.offset + query.limit };
}

export function previousPreviewQuery(query: PreviewQuery): PreviewQuery | null {
  if (query.offset <= 0) return null;
  return { ...query, offset: Math.max(0, query.offset - query.limit) };
}

export function canGeneratePreview(status: string): boolean {
  return status === "confirmed";
}

export function canContinueToCommit(status: string, preview: PreviewSummary | null): boolean {
  return status === "confirmed" && preview !== null && preview.ready_to_commit === true;
}

export function workflowGatesFrom(
  relationshipsOk: boolean,
  preview: { ready_to_commit: boolean } | null,
): WorkflowGates {
  return {
    relationshipsResolved: relationshipsOk,
    previewExists: preview !== null,
    readyToCommit: preview?.ready_to_commit === true,
  };
}

export function resultLoadPlan(status: string): "commit-get" | "preview-get" {
  return status === "committed" ? "commit-get" : "preview-get";
}

export function importEntryPath(jobId: string, status: string): string {
  if (status === "committed" || status === "committing") return `/imports/${jobId}/result`;
  return `/imports/${jobId}/inspect`;
}

export function commitButtonMode(input: {
  status: string;
  phase: "confirm" | "committing" | "committed";
  preview: PreviewSummary | null;
  failureCode: string | null;
}): CommitButtonMode {
  if (input.phase === "committed" || input.status === "committed") return "hidden";
  if (input.phase === "committing" || input.status === "committing") return "disabled";
  if (
    input.failureCode === "commit_in_progress" &&
    input.status === "confirmed" &&
    input.preview?.ready_to_commit === true
  ) {
    return "retry";
  }
  if (input.failureCode && input.failureCode !== "duplicate_submit" && !commitFailureRetryable(input.failureCode)) {
    return "disabled";
  }
  if (!canContinueToCommit(input.status, input.preview)) return "disabled";
  return "enabled";
}

export function commitFailureRetryable(code: string): boolean {
  return code === "commit_in_progress" || code === "network_error" || code === "timeout";
}

export function planRecovery(code: string, jobId: string, message: string): PlanRecovery {
  const base: PlanRecovery = {
    title: "The import could not continue",
    body: message,
    href: null,
    hrefLabel: null,
    offerGenerate: false,
    retryCommit: false,
  };
  switch (code) {
    case "preview_not_found":
      return { ...base, title: "No current preview", offerGenerate: true };
    case "relationships_not_resolved":
      return {
        ...base,
        title: "Relationships are not resolved",
        href: `/imports/${jobId}/relationships`,
        hrefLabel: "Back to relationships",
      };
    case "mapping_not_confirmed":
      return {
        ...base,
        title: "Mapping is not confirmed",
        href: `/imports/${jobId}/mapping`,
        hrefLabel: "Back to mapping",
      };
    case "mapping_locked":
      return {
        ...base,
        title: "This import is locked",
        body: message || "This import can no longer be edited.",
      };
    case "preview_required":
      return {
        ...base,
        title: "A preview is required",
        href: `/imports/${jobId}/preview`,
        hrefLabel: "Go to preview",
      };
    case "preview_stale":
      return {
        ...base,
        title: "This preview is out of date",
        body: `${message} Generate a new preview before committing. Reconfirming mappings invalidates the current relationship snapshot and this preview.`,
        href: `/imports/${jobId}/preview`,
        hrefLabel: "Regenerate preview",
      };
    case "preview_blocked":
      return {
        ...base,
        title: "Commit is blocked",
        body: `${message} Blocking errors have to be cleared before this import can be committed. The commit was not retried.`,
        href: `/imports/${jobId}/preview`,
        hrefLabel: "Review blocking errors",
      };
    case "source_unavailable":
      return { ...base, title: "Source file unavailable" };
    case "commit_in_progress":
      return {
        ...base,
        title: "Another import is committing",
        retryCommit: true,
      };
    case "already_committed":
      return { ...base, title: "This import is already committed" };
    case "import_not_found":
      return { ...base, title: "Import not found" };
    case "not_committed":
      return { ...base, title: "This import is not committed" };
    case "schema_version_mismatch":
      return { ...base, title: "Schema version mismatch" };
    default:
      return base;
  }
}

export function issueExplanation(issue: ImportIssue): string {
  if (issue.code === "sheet_skipped") {
    return `${issue.message} This sheet is left out of the import. A skipped sheet is a warning and does not, by itself, block commit.`;
  }
  return issue.message;
}

export function rowIssueKey(sheetName: string, sourceRow: number): string {
  return `${sheetName}\n${sourceRow}`;
}

export function partitionIssues(
  issues: readonly ImportIssue[],
  rows: readonly PreviewRow[],
): { attached: Map<string, ImportIssue[]>; listed: ImportIssue[] } {
  const visible = new Set(rows.map((row) => rowIssueKey(row.sheet_name, row.source_row)));
  const attached = new Map<string, ImportIssue[]>();
  const listed: ImportIssue[] = [];
  for (const issue of issues) {
    if (issue.sheet_name !== null && issue.source_row !== null && visible.has(rowIssueKey(issue.sheet_name, issue.source_row))) {
      const key = rowIssueKey(issue.sheet_name, issue.source_row);
      const group = attached.get(key) ?? [];
      group.push(issue);
      attached.set(key, group);
      continue;
    }
    listed.push(issue);
  }
  return { attached, listed };
}

export function blockingIssues(issues: readonly ImportIssue[]): ImportIssue[] {
  return issues.filter((issue) => issue.blocks_commit);
}

export function warningIssues(issues: readonly ImportIssue[]): ImportIssue[] {
  return issues.filter((issue) => !issue.blocks_commit);
}

export function formatFieldValue(value: unknown): string {
  if (value === null) return "null";
  if (typeof value === "string") return value === "" ? "empty string" : value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

export function formatRawValue(raw: string): string {
  return raw === "" ? "empty string" : raw;
}

export function transformedDiffers(field: PreviewField): boolean {
  if (typeof field.value === "string") return field.value !== field.raw;
  if (field.value === null) return field.raw !== "";
  return JSON.stringify(field.value) !== field.raw;
}

export function fieldKindLabel(kind: string): string {
  if (kind === "canonical") return "Canonical";
  if (kind === "custom") return "Custom";
  return kind;
}

export function outcomeLabel(outcome: string): string {
  if (outcome === "valid") return "Valid";
  if (outcome === "warning") return "Warning";
  if (outcome === "error") return "Error";
  return outcome;
}

export function actionLabel(action: string): string {
  if (action === "insert") return "Insert";
  if (action === "reject") return "Reject";
  if (action === "update") return "Update";
  if (action === "unchanged") return "Unchanged";
  return action;
}

export function severityLabel(severity: string): string {
  if (severity === "error") return "Error";
  if (severity === "warning") return "Warning";
  return severity;
}

export function sheetOptions(sheetNames: readonly string[], skipped: readonly string[], rows: readonly PreviewRow[]): string[] {
  const names = new Set<string>();
  for (const name of sheetNames) names.add(name);
  for (const name of skipped) names.add(name);
  for (const row of rows) names.add(row.sheet_name);
  return [...names].sort((left, right) => left.localeCompare(right));
}

export function duplicateSubmit(message: string): RelayFailure {
  return { ok: false, status: 0, code: "duplicate_submit", message };
}

export function parsePreviewSummary(value: unknown): PreviewSummary | null {
  if (!isRecord(value) || !UUID.test(stringOf(value.job_id) ?? "")) return null;
  if (!UUID.test(stringOf(value.resolution_id) ?? "")) return null;
  const mappingRevision = numberOf(value.mapping_revision);
  const insertCount = numberOf(value.insert_count);
  const rejectCount = numberOf(value.reject_count);
  const updateCount = numberOf(value.update_count);
  const unchangedCount = numberOf(value.unchanged_count);
  const blockingCount = numberOf(value.blocking_count);
  const warningCount = numberOf(value.warning_count);
  const entities = parseEntities(value.entities);
  const skipped = stringArray(value.skipped_sheets);
  if (
    mappingRevision === null ||
    insertCount === null ||
    rejectCount === null ||
    updateCount === null ||
    unchangedCount === null ||
    blockingCount === null ||
    warningCount === null ||
    entities === null ||
    skipped === null ||
    typeof value.ready_to_commit !== "boolean" ||
    typeof value.schema_version !== "string" ||
    typeof value.source_sha256 !== "string" ||
    typeof value.content_hash !== "string"
  ) {
    return null;
  }
  return {
    job_id: value.job_id as string,
    mapping_revision: mappingRevision,
    resolution_id: value.resolution_id as string,
    schema_version: value.schema_version,
    source_sha256: value.source_sha256,
    content_hash: value.content_hash,
    insert_count: insertCount,
    reject_count: rejectCount,
    update_count: updateCount,
    unchanged_count: unchangedCount,
    blocking_count: blockingCount,
    warning_count: warningCount,
    ready_to_commit: value.ready_to_commit,
    skipped_sheets: skipped,
    entities,
  };
}

export function parsePreviewPage(value: unknown): PreviewPage | null {
  const summary = parsePreviewSummary(value);
  if (!summary || !isRecord(value)) return null;
  const total = numberOf(value.total);
  const limit = numberOf(value.limit);
  const offset = numberOf(value.offset);
  const rows = arrayOf(value.rows).map(parsePreviewRow);
  if (total === null || limit === null || offset === null || rows.some((row) => row === null)) return null;
  return { ...summary, total, limit, offset, rows: rows as PreviewRow[] };
}

export function parseIssueList(value: unknown): IssueList | null {
  if (!isRecord(value) || !UUID.test(stringOf(value.job_id) ?? "")) return null;
  const revision = value.mapping_revision === null ? null : numberOf(value.mapping_revision);
  if (value.mapping_revision !== null && revision === null) return null;
  const issues = arrayOf(value.issues).map(parseIssue);
  if (issues.some((issue) => issue === null)) return null;
  return { job_id: value.job_id as string, mapping_revision: revision, issues: issues as ImportIssue[] };
}

export function parseCommitSummary(value: unknown): CommitSummary | null {
  if (!isRecord(value) || !UUID.test(stringOf(value.job_id) ?? "")) return null;
  const mappingRevision = numberOf(value.mapping_revision);
  const inserted = numberOf(value.inserted_count);
  const warnings = numberOf(value.warning_count);
  const entities = parseEntities(value.entities);
  const skipped = stringArray(value.skipped_sheets);
  const imported = value.imported_at === null ? null : stringOf(value.imported_at);
  if (
    typeof value.status !== "string" ||
    typeof value.schema_version !== "string" ||
    mappingRevision === null ||
    inserted === null ||
    warnings === null ||
    entities === null ||
    skipped === null ||
    (value.imported_at !== null && imported === null)
  ) {
    return null;
  }
  return {
    job_id: value.job_id as string,
    status: value.status,
    mapping_revision: mappingRevision,
    schema_version: value.schema_version,
    inserted_count: inserted,
    entities,
    warning_count: warnings,
    skipped_sheets: skipped,
    imported_at: imported,
  };
}

function parsePreviewRow(value: unknown): PreviewRow | null {
  if (!isRecord(value) || typeof value.sheet_name !== "string") return null;
  const sourceRow = numberOf(value.source_row);
  if (sourceRow === null || typeof value.proposed_action !== "string" || typeof value.row_outcome !== "string") return null;
  const fields = arrayOf(value.fields).map(parsePreviewField);
  if (fields.some((field) => field === null)) return null;
  const entity = value.entity_type === null ? null : stringOf(value.entity_type);
  const identifier = value.source_identifier === null ? null : stringOf(value.source_identifier);
  if ((value.entity_type !== null && entity === null) || (value.source_identifier !== null && identifier === null)) return null;
  return {
    sheet_name: value.sheet_name,
    source_row: sourceRow,
    entity_type: entity,
    source_identifier: identifier,
    proposed_action: value.proposed_action,
    row_outcome: value.row_outcome,
    fields: fields as PreviewField[],
  };
}

function parsePreviewField(value: unknown): PreviewField | null {
  if (!isRecord(value)) return null;
  if (typeof value.kind !== "string" || typeof value.name !== "string" || typeof value.source_field !== "string") return null;
  if (typeof value.raw !== "string" || !("value" in value)) return null;
  return {
    kind: value.kind,
    name: value.name,
    source_field: value.source_field,
    raw: value.raw,
    value: value.value,
  };
}

function parseIssue(value: unknown): ImportIssue | null {
  if (!isRecord(value)) return null;
  if (typeof value.severity !== "string" || typeof value.code !== "string" || typeof value.message !== "string") return null;
  if (typeof value.origin !== "string" || typeof value.blocks_commit !== "boolean") return null;
  const sheet = nullableString(value.sheet_name);
  const field = nullableString(value.field_name);
  const target = nullableString(value.target_entity);
  const targetId = nullableString(value.target_identifier);
  const sourceRow = value.source_row === null ? null : numberOf(value.source_row);
  if (
    sheet === undefined ||
    field === undefined ||
    target === undefined ||
    targetId === undefined ||
    (value.source_row !== null && sourceRow === null)
  ) {
    return null;
  }
  return {
    severity: value.severity,
    sheet_name: sheet,
    source_row: sourceRow,
    field_name: field,
    code: value.code,
    target_entity: target,
    target_identifier: targetId,
    message: value.message,
    blocks_commit: value.blocks_commit,
    origin: value.origin,
  };
}

function parseEntities(value: unknown): EntityCount[] | null {
  const entities = arrayOf(value).map((entry) => {
    if (!isRecord(entry) || typeof entry.entity_type !== "string") return null;
    const count = numberOf(entry.count);
    if (count === null) return null;
    return { entity_type: entry.entity_type, count };
  });
  if (entities.some((entry) => entry === null)) return null;
  return entities as EntityCount[];
}

function stringArray(value: unknown): string[] | null {
  if (!Array.isArray(value) || value.some((entry) => typeof entry !== "string")) return null;
  return value;
}

function arrayOf(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object";
}

function stringOf(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function numberOf(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function nullableString(value: unknown): string | null | undefined {
  if (value === null) return null;
  return typeof value === "string" ? value : undefined;
}

function scalar(value: string | string[] | undefined): string {
  if (Array.isArray(value)) return value[0] ?? "";
  return value ?? "";
}
