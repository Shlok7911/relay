import { readRelayFailure, type RelayFailure } from "@/lib/api/errors";
import { isSubstantiveExcerpt, parseCitation, type Citation } from "@/lib/assistant/answer";
import {
  parseStructuredEvidence,
  type StructuredEvidence,
} from "@/lib/assistant/structured";

export type AnswerStatus =
  | "answered"
  | "partial"
  | "clarification_needed"
  | "insufficient_evidence"
  | "unsupported"
  | "provider_error";

export type RouteKind = "documents" | "structured_data" | "hybrid" | "clarification" | "unsupported";

export type ConflictClassification =
  | "verified_agreement"
  | "apparent_discrepancy"
  | "genuine_contradiction"
  | "missing_evidence"
  | "unresolved_ambiguity";

export type RoutingDecision = {
  route: RouteKind;
  interpreted_intent: string | null;
  required_capabilities: string[];
  candidate_document_ids: string[];
  candidate_dataset_ids: string[];
  clarification_question: string | null;
  clarification_options: string[];
  reasoning_summary: string;
  warnings: string[];
};

export type EvidenceConflict = {
  classification: ConflictClassification;
  summary: string;
  document_markers: number[];
  structured_labels: string[];
  left_value: string | null;
  right_value: string | null;
};

export type CapabilityError = {
  capability: string;
  code: string;
  message: string;
};

export type StructuredSourceRef = {
  dataset_id: string;
  dataset_name: string;
  version_id: string | null;
  version_number: number | null;
  table_id: string | null;
  table_name: string | null;
  filename: string | null;
};

export type StructuredMemory = {
  metric_id: string;
  secondary_metric_id: string | null;
  budget_stem: string | null;
  grain: "day" | "month" | "quarter" | "year" | null;
  period_start: string | null;
  period_end: string | null;
  period_label: string | null;
  group_by: string[];
  filters: { kind: string; operator: string; value: string }[];
  comparison: boolean;
  aggregation: "sum" | "count" | "rows" | "max";
  dataset_name: string | null;
  reporting_currency?: string | null;
  conversion_mode?: string | null;
  valuation_purpose?: string | null;
  relationship_ids?: string[];
  source_table_id?: string | null;
  source_grain?: string | null;
  join_summary?: string | null;
  result_limit?: number | null;
};

export type AnalyticalIntent = {
  clarification_dimension: string | null;
  attribute: string | null;
  aggregation: string | null;
  metric_id: string | null;
  dataset_name: string | null;
  group_by: string[];
};

export type ConversationContext = {
  original_question: string | null;
  interpreted_intent: string | null;
  last_route: RouteKind | null;
  last_status: AnswerStatus | null;
  candidate_document_ids: string[];
  candidate_dataset_ids: string[];
  applied_filters: string[];
  date_order: "mdy" | "dmy" | null;
  pending_clarification: string | null;
  pending_options: string[];
  structured_memory: StructuredMemory | null;
  subject_label: string | null;
  subject_kind: string | null;
  clarification_dimension: string | null;
  analytical_intent: AnalyticalIntent | null;
};

export type UnifiedAssistantResponse = {
  status: AnswerStatus;
  question: string;
  interpreted_intent: string | null;
  answer: string;
  route: RouteKind;
  routing: RoutingDecision | null;
  citations: Citation[];
  structured_sources: StructuredSourceRef[];
  structured_evidence: StructuredEvidence | null;
  conflicts: EvidenceConflict[];
  inferences: string[];
  limitations: string[];
  warnings: string[];
  missing_evidence: string[];
  document_error: CapabilityError | null;
  structured_error: CapabilityError | null;
  clarification_question: string | null;
  clarification_options: string[];
  applied_filters: string[];
  aggregations: StructuredEvidence["aggregations"];
  matched_record_count: number;
  excluded_record_count: number;
  used_fallback: boolean;
  suggested_questions: string[];
  conversation_context: ConversationContext;
  sources_used: string[];
  execution: GraphExecution | null;
};

export type GraphExecution = {
  branch: string;
  nodes: string[];
  retry_count: number;
  duration_ms: number;
  validation_status: string;
  continuity: string;
  abstention_reason: string | null;
};

const STATUSES = new Set<AnswerStatus>([
  "answered",
  "partial",
  "clarification_needed",
  "insufficient_evidence",
  "unsupported",
  "provider_error",
]);

const ROUTES = new Set<RouteKind>([
  "documents",
  "structured_data",
  "hybrid",
  "clarification",
  "unsupported",
]);

const CONFLICTS = new Set<ConflictClassification>([
  "verified_agreement",
  "apparent_discrepancy",
  "genuine_contradiction",
  "missing_evidence",
  "unresolved_ambiguity",
]);

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function buildUnifiedRequest(
  question: string,
  conversationContext: ConversationContext | null,
): { question: string; conversation_context?: ConversationContext } {
  const payload: { question: string; conversation_context?: ConversationContext } = {
    question: question.trim(),
  };
  if (conversationContext) payload.conversation_context = conversationContext;
  return payload;
}

export async function submitUnifiedQuery(
  question: string,
  conversationContext: ConversationContext | null,
  fetchImpl: typeof fetch = fetch,
): Promise<{ ok: true; result: UnifiedAssistantResponse } | { ok: false; failure: RelayFailure }> {
  try {
    const response = await fetchImpl("/api/relay/assistant/query", {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json" },
      body: JSON.stringify(buildUnifiedRequest(question, conversationContext)),
    });
    if (!response.ok) {
      return { ok: false, failure: await readRelayFailure(response) };
    }
    const result = parseUnifiedResponse(await response.json());
    if (!result) {
      return {
        ok: false,
        failure: {
          ok: false,
          status: response.status,
          code: "invalid_assistant_response",
          message: "The assistant response was not recognised.",
        },
      };
    }
    return { ok: true, result };
  } catch (error) {
    const timedOut = error instanceof Error && (error.name === "TimeoutError" || error.name === "AbortError");
    return {
      ok: false,
      failure: {
        ok: false,
        status: 0,
        code: timedOut ? "timeout" : "network_error",
        message: timedOut
          ? "The workspace service took too long to respond."
          : "The workspace service could not be reached.",
      },
    };
  }
}

export function parseUnifiedResponse(value: unknown): UnifiedAssistantResponse | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (typeof record.answer !== "string" || !record.answer.trim()) return null;
  if (typeof record.question !== "string") return null;
  if (typeof record.status !== "string" || !STATUSES.has(record.status as AnswerStatus)) return null;
  if (typeof record.route !== "string" || !ROUTES.has(record.route as RouteKind)) return null;
  const context = parseConversationContext(record.conversation_context);
  if (!context) return null;
  const citations: Citation[] = [];
  if (record.citations !== undefined) {
    if (!Array.isArray(record.citations)) return null;
    for (const item of record.citations) {
      const citation = parseCitation(item);
      if (!citation) {
        if (blankCitation(item)) continue;
        return null;
      }
      if (!isSubstantiveExcerpt(citation.excerpt)) continue;
      citations.push(citation);
    }
  }
  const structuredEvidence =
    record.structured_evidence === undefined || record.structured_evidence === null
      ? null
      : parseStructuredEvidence(record.structured_evidence);
  if (record.structured_evidence != null && !structuredEvidence) return null;
  return {
    status: record.status as AnswerStatus,
    question: record.question,
    interpreted_intent: asOptionalString(record.interpreted_intent),
    answer: record.answer,
    route: record.route as RouteKind,
    routing: parseRouting(record.routing),
    citations,
    structured_sources: parseSources(record.structured_sources),
    structured_evidence: structuredEvidence,
    conflicts: parseConflicts(record.conflicts),
    inferences: asStringList(record.inferences),
    limitations: asStringList(record.limitations),
    warnings: asStringList(record.warnings),
    missing_evidence: asStringList(record.missing_evidence),
    document_error: parseCapabilityError(record.document_error),
    structured_error: parseCapabilityError(record.structured_error),
    clarification_question: asOptionalString(record.clarification_question),
    clarification_options: asStringList(record.clarification_options),
    applied_filters: asStringList(record.applied_filters),
    aggregations: structuredEvidence?.aggregations ?? [],
    matched_record_count: asNonNegInt(record.matched_record_count),
    excluded_record_count: asNonNegInt(record.excluded_record_count),
    used_fallback: record.used_fallback === true,
    suggested_questions: asStringList(record.suggested_questions),
    conversation_context: context,
    sources_used: asStringList(record.sources_used),
    execution: parseExecution(record.execution),
  };
}

function parseExecution(value: unknown): GraphExecution | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (typeof record.branch !== "string" || !record.branch.trim()) return null;
  if (!Array.isArray(record.nodes) || record.nodes.some((item) => typeof item !== "string")) return null;
  return {
    branch: record.branch,
    nodes: record.nodes as string[],
    retry_count: asNonNegInt(record.retry_count),
    duration_ms: typeof record.duration_ms === "number" && Number.isFinite(record.duration_ms) ? record.duration_ms : 0,
    validation_status: typeof record.validation_status === "string" ? record.validation_status : "",
    continuity: typeof record.continuity === "string" ? record.continuity : "fresh",
    abstention_reason: asOptionalString(record.abstention_reason),
  };
}

export function conflictLabel(classification: ConflictClassification): string {
  switch (classification) {
    case "verified_agreement":
      return "Agreement";
    case "apparent_discrepancy":
      return "Apparent discrepancy";
    case "genuine_contradiction":
      return "Contradiction";
    case "missing_evidence":
      return "Missing evidence";
    case "unresolved_ambiguity":
      return "Ambiguity";
  }
}

export function statusHeading(status: AnswerStatus): string {
  switch (status) {
    case "answered":
      return "Answer";
    case "partial":
      return "Partial answer";
    case "clarification_needed":
      return "Clarification needed";
    case "insufficient_evidence":
      return "Not enough supporting evidence";
    case "unsupported":
      return "Outside current capabilities";
    case "provider_error":
      return "Assistant unavailable";
  }
}

function parseConversationContext(value: unknown): ConversationContext | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  const lastRoute =
    record.last_route === null || record.last_route === undefined
      ? null
      : typeof record.last_route === "string" && ROUTES.has(record.last_route as RouteKind)
        ? (record.last_route as RouteKind)
        : null;
  const lastStatus =
    record.last_status === null || record.last_status === undefined
      ? null
      : typeof record.last_status === "string" && STATUSES.has(record.last_status as AnswerStatus)
        ? (record.last_status as AnswerStatus)
        : null;
  const dateOrder =
    record.date_order === "mdy" || record.date_order === "dmy" ? record.date_order : null;
  return {
    original_question: asOptionalString(record.original_question),
    interpreted_intent: asOptionalString(record.interpreted_intent),
    last_route: lastRoute,
    last_status: lastStatus,
    candidate_document_ids: asUuidList(record.candidate_document_ids),
    candidate_dataset_ids: asUuidList(record.candidate_dataset_ids),
    applied_filters: asStringList(record.applied_filters),
    date_order: dateOrder,
    pending_clarification: asOptionalString(record.pending_clarification),
    pending_options: asStringList(record.pending_options),
    structured_memory: parseStructuredMemory(record.structured_memory),
    subject_label: asOptionalString(record.subject_label),
    subject_kind: asOptionalString(record.subject_kind),
    clarification_dimension: asOptionalString(record.clarification_dimension),
    analytical_intent: parseAnalyticalIntent(record.analytical_intent),
  };
}

function parseAnalyticalIntent(value: unknown): AnalyticalIntent | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  return {
    clarification_dimension: asOptionalString(record.clarification_dimension),
    attribute: asOptionalString(record.attribute),
    aggregation: asOptionalString(record.aggregation),
    metric_id: asOptionalString(record.metric_id),
    dataset_name: asOptionalString(record.dataset_name),
    group_by: asStringList(record.group_by),
  };
}

function parseStructuredMemory(value: unknown): StructuredMemory | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (typeof record.metric_id !== "string" || !record.metric_id.trim()) return null;
  const grain = record.grain;
  const aggregation = record.aggregation;
  const filters = Array.isArray(record.filters)
    ? record.filters.flatMap((item) => {
        if (!item || typeof item !== "object") return [];
        const filter = item as Record<string, unknown>;
        if (typeof filter.kind !== "string" || typeof filter.operator !== "string" || typeof filter.value !== "string") {
          return [];
        }
        return [{ kind: filter.kind, operator: filter.operator, value: filter.value }];
      })
    : [];
  return {
    metric_id: record.metric_id,
    secondary_metric_id: asOptionalString(record.secondary_metric_id),
    budget_stem: asOptionalString(record.budget_stem),
    grain: grain === "day" || grain === "month" || grain === "quarter" || grain === "year" ? grain : null,
    period_start: asOptionalString(record.period_start),
    period_end: asOptionalString(record.period_end),
    period_label: asOptionalString(record.period_label),
    group_by: asStringList(record.group_by),
    filters,
    comparison: record.comparison === true,
    aggregation:
      aggregation === "sum" || aggregation === "count" || aggregation === "rows" || aggregation === "max"
        ? aggregation
        : "sum",
    dataset_name: asOptionalString(record.dataset_name),
    reporting_currency: asOptionalString(record.reporting_currency),
    conversion_mode: asOptionalString(record.conversion_mode),
    valuation_purpose: asOptionalString(record.valuation_purpose),
    relationship_ids: asUuidList(record.relationship_ids),
    source_table_id: asOptionalString(record.source_table_id),
    source_grain: asOptionalString(record.source_grain),
    join_summary: asOptionalString(record.join_summary),
    result_limit: asNullableInt(record.result_limit),
  };
}

function parseRouting(value: unknown): RoutingDecision | null {
  if (value === undefined || value === null) return null;
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (typeof record.route !== "string" || !ROUTES.has(record.route as RouteKind)) return null;
  return {
    route: record.route as RouteKind,
    interpreted_intent: asOptionalString(record.interpreted_intent),
    required_capabilities: asStringList(record.required_capabilities),
    candidate_document_ids: asUuidList(record.candidate_document_ids),
    candidate_dataset_ids: asUuidList(record.candidate_dataset_ids),
    clarification_question: asOptionalString(record.clarification_question),
    clarification_options: asStringList(record.clarification_options),
    reasoning_summary: asOptionalString(record.reasoning_summary) ?? "",
    warnings: asStringList(record.warnings),
  };
}

function parseConflicts(value: unknown): EvidenceConflict[] {
  if (!Array.isArray(value)) return [];
  const items: EvidenceConflict[] = [];
  for (const entry of value) {
    if (!entry || typeof entry !== "object") continue;
    const record = entry as Record<string, unknown>;
    if (typeof record.summary !== "string" || !record.summary.trim()) continue;
    const classification =
      typeof record.classification === "string" && CONFLICTS.has(record.classification as ConflictClassification)
        ? (record.classification as ConflictClassification)
        : "unresolved_ambiguity";
    items.push({
      classification,
      summary: record.summary.trim(),
      document_markers: Array.isArray(record.document_markers)
        ? record.document_markers.filter((item): item is number => typeof item === "number" && item > 0)
        : [],
      structured_labels: asStringList(record.structured_labels),
      left_value: asOptionalString(record.left_value),
      right_value: asOptionalString(record.right_value),
    });
  }
  return items;
}

function blankCitation(value: unknown): boolean {
  if (!value || typeof value !== "object") return false;
  const record = value as Record<string, unknown>;
  const filename = typeof record.filename === "string" ? record.filename.trim() : "";
  const excerpt = typeof record.excerpt === "string" ? record.excerpt : "";
  return !filename || !excerpt.trim() || !isSubstantiveExcerpt(excerpt);
}

function parseSources(value: unknown): StructuredSourceRef[] {
  if (!Array.isArray(value)) return [];
  const items: StructuredSourceRef[] = [];
  for (const entry of value) {
    if (!entry || typeof entry !== "object") continue;
    const rec = entry as Record<string, unknown>;
    if (typeof rec.dataset_id !== "string" || !rec.dataset_id.trim()) continue;
    if (typeof rec.dataset_name !== "string" || !rec.dataset_name.trim()) continue;
    items.push({
      dataset_id: rec.dataset_id,
      dataset_name: rec.dataset_name,
      version_id: typeof rec.version_id === "string" ? rec.version_id : null,
      version_number: typeof rec.version_number === "number" ? rec.version_number : null,
      table_id: typeof rec.table_id === "string" ? rec.table_id : null,
      table_name: typeof rec.table_name === "string" ? rec.table_name : null,
      filename: typeof rec.filename === "string" ? rec.filename : null,
    });
  }
  return items;
}

function parseCapabilityError(value: unknown): CapabilityError | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (typeof record.message !== "string" || !record.message.trim()) return null;
  return {
    capability: typeof record.capability === "string" ? record.capability : "unknown",
    code: typeof record.code === "string" ? record.code : "capability_failed",
    message: record.message.trim(),
  };
}

function asOptionalString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function asStringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => (typeof item === "string" && item.trim() ? [item.trim()] : []));
}

function asUuidList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => (typeof item === "string" && UUID.test(item) ? [item] : []));
}

function asNonNegInt(value: unknown): number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : 0;
}

function asNullableInt(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) ? value : null;
}
