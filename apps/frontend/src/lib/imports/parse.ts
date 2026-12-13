import type {
  AssistAlternative,
  AssistLatestAttempt,
  AssistSuggestion,
  ColumnProfile,
  DiscoveredSheet,
  DriftItem,
  ImportCreated,
  ImportJob,
  MappingAssist,
  MappingConfirmed,
  MappingProfile,
  RelationshipCandidate,
  SavedMapping,
  SheetList,
  SheetSuggestions,
  SheetView,
  Suggestion,
  SuggestionList,
} from "@/lib/imports/types";

const UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function parseImportCreated(value: unknown): ImportCreated | null {
  if (!isRecord(value) || !UUID.test(stringOf(value.job_id) ?? "")) return null;
  const sheets = arrayOf(value.sheets).map(parseDiscoveredSheet);
  if (sheets.some((sheet) => sheet === null)) return null;
  return {
    job_id: stringOf(value.job_id) as string,
    status: stringOf(value.status) ?? "",
    filename: stringOf(value.filename) ?? "",
    sha256: stringOf(value.sha256) ?? "",
    size: numberOf(value.size) ?? 0,
    media_type: stringOf(value.media_type) ?? "",
    structural_fingerprint: stringOf(value.structural_fingerprint) ?? "",
    mapping_profile_id: stringOf(value.mapping_profile_id),
    fingerprint_matches:
      value.fingerprint_matches === null || typeof value.fingerprint_matches === "boolean"
        ? value.fingerprint_matches
        : null,
    sheets: sheets as DiscoveredSheet[],
    saved_mappings: arrayOf(value.saved_mappings),
    drift: arrayOf(value.drift).filter(isDrift),
  };
}

export function parseImportJob(value: unknown): ImportJob | null {
  if (!isRecord(value) || !UUID.test(stringOf(value.id) ?? "")) return null;
  if (typeof value.filename !== "string" || typeof value.status !== "string") return null;
  if (typeof value.created_at !== "string") return null;
  return {
    id: value.id as string,
    status: value.status,
    filename: value.filename,
    sha256: stringOf(value.sha256) ?? "",
    mapping_revision: numberOf(value.mapping_revision) ?? 0,
    mapping_profile_id: stringOf(value.mapping_profile_id),
    allow_partial: value.allow_partial === true,
    sheet_count: numberOf(value.sheet_count) ?? 0,
    row_count: numberOf(value.row_count) ?? 0,
    column_count: numberOf(value.column_count) ?? 0,
    candidate_count: numberOf(value.candidate_count) ?? 0,
    created_at: value.created_at,
  };
}

export function parseSheetList(value: unknown): SheetList | null {
  if (!isRecord(value) || !UUID.test(stringOf(value.job_id) ?? "")) return null;
  const sheets = arrayOf(value.sheets).map(parseSheet);
  if (sheets.some((sheet) => sheet === null)) return null;
  return { job_id: value.job_id as string, sheets: sheets as SheetView[] };
}

export function parseSuggestionList(value: unknown): SuggestionList | null {
  if (!isRecord(value) || !UUID.test(stringOf(value.job_id) ?? "")) return null;
  const groups = arrayOf(value.suggestions).map(parseSuggestionGroup);
  if (groups.some((group) => group === null)) return null;
  return { job_id: value.job_id as string, suggestions: groups as SheetSuggestions[] };
}

export function parseMappingConfirmed(value: unknown): MappingConfirmed | null {
  if (!isRecord(value) || !UUID.test(stringOf(value.job_id) ?? "")) return null;
  if (typeof value.status !== "string") return null;
  if (!UUID.test(stringOf(value.mapping_profile_id) ?? "")) return null;
  const revision = numberOf(value.mapping_revision);
  if (revision === null) return null;
  const mappings = arrayOf(value.mappings).map(parseSavedMapping);
  if (mappings.some((mapping) => mapping === null)) return null;
  return {
    job_id: value.job_id as string,
    status: value.status,
    mapping_revision: revision,
    mapping_profile_id: value.mapping_profile_id as string,
    allow_partial: value.allow_partial === true,
    mappings: mappings as SavedMapping[],
  };
}

export function parseMappingAssist(value: unknown): MappingAssist | null {
  if (!isRecord(value) || !UUID.test(stringOf(value.job_id) ?? "") || !UUID.test(stringOf(value.run_id) ?? "")) {
    return null;
  }
  const attempt = numberOf(value.attempt_number);
  if (
    attempt === null ||
    typeof value.status !== "string" ||
    typeof value.current !== "boolean" ||
    typeof value.provider !== "string" ||
    typeof value.model !== "string" ||
    typeof value.prompt_version !== "string" ||
    typeof value.reused !== "boolean" ||
    typeof value.context_sha256 !== "string" ||
    typeof value.schema_version !== "string" ||
    typeof value.structural_fingerprint !== "string"
  ) {
    return null;
  }
  const failure = nullableString(value.failure_code);
  if (failure === undefined) return null;
  const savedProfileId = nullableString(value.saved_profile_id);
  if (savedProfileId === undefined) return null;
  if (savedProfileId !== null && !UUID.test(savedProfileId)) return null;
  const savedProfileVersion = nullableNumber(value.saved_profile_version);
  if (savedProfileVersion === undefined) return null;
  const latest = parseLatestAttempt(value.latest_attempt);
  if (latest === undefined) return null;
  const suggestions = arrayOf(value.suggestions).map(parseAssistSuggestion);
  if (suggestions.some((suggestion) => suggestion === null)) return null;
  return {
    job_id: value.job_id as string,
    run_id: value.run_id as string,
    attempt_number: attempt,
    status: value.status,
    current: value.current,
    failure_code: failure,
    context_sha256: value.context_sha256,
    schema_version: value.schema_version,
    structural_fingerprint: value.structural_fingerprint,
    saved_profile_id: savedProfileId,
    saved_profile_version: savedProfileVersion,
    provider: value.provider,
    model: value.model,
    prompt_version: value.prompt_version,
    reused: value.reused,
    latest_attempt: latest,
    suggestions: suggestions as AssistSuggestion[],
  };
}

export function parseMappingProfiles(value: unknown): MappingProfile[] | null {
  if (!isRecord(value) || !Array.isArray(value.profiles)) return null;
  const profiles = value.profiles.map(parseProfile);
  if (profiles.some((profile) => profile === null)) return null;
  return profiles as MappingProfile[];
}

function parseDiscoveredSheet(value: unknown): DiscoveredSheet | null {
  const sheet = parseSheet(value);
  if (!sheet || !isRecord(value)) return null;
  const explanation = arrayOf(value.explanation).filter((line): line is string => typeof line === "string");
  return { ...sheet, explanation };
}

function parseSheet(value: unknown): SheetView | null {
  if (!isRecord(value) || typeof value.name !== "string") return null;
  const columns = arrayOf(value.columns).map(parseColumn);
  if (columns.some((column) => column === null)) return null;
  const candidates = arrayOf(value.relationship_candidates).map(parseCandidate);
  if (candidates.some((candidate) => candidate === null)) return null;
  return {
    name: value.name,
    header_row: numberOf(value.header_row) ?? 0,
    row_count: numberOf(value.row_count) ?? 0,
    column_count: numberOf(value.column_count) ?? 0,
    classified_entity: stringOf(value.classified_entity),
    classification_rank: numberOf(value.classification_rank) ?? 0,
    columns: columns as ColumnProfile[],
    relationship_candidates: candidates as RelationshipCandidate[],
  };
}

function parseColumn(value: unknown): ColumnProfile | null {
  if (!isRecord(value) || typeof value.source_name !== "string") return null;
  return {
    source_name: value.source_name,
    ordinal: numberOf(value.ordinal) ?? 0,
    inferred_type: stringOf(value.inferred_type),
    null_count: numberOf(value.null_count) ?? 0,
    null_ratio: numberOf(value.null_ratio) ?? 0,
    distinct_count: numberOf(value.distinct_count) ?? 0,
    distinct_ratio: numberOf(value.distinct_ratio) ?? 0,
    min_value: stringOf(value.min_value),
    max_value: stringOf(value.max_value),
    date_formats: numberRecord(value.date_formats),
    currencies: numberRecord(value.currencies),
    sample_values: arrayOf(value.sample_values).filter((item): item is string => typeof item === "string"),
    pattern_tags: arrayOf(value.pattern_tags).filter((item): item is string => typeof item === "string"),
  };
}

function parseCandidate(value: unknown): RelationshipCandidate | null {
  if (!isRecord(value) || typeof value.left_column !== "string" || typeof value.right_column !== "string") {
    return null;
  }
  return {
    left_column: value.left_column,
    right_column: value.right_column,
    right_sheet: stringOf(value.right_sheet) ?? "",
    overlap_count: numberOf(value.overlap_count) ?? 0,
    left_coverage: numberOf(value.left_coverage) ?? 0,
    right_coverage: numberOf(value.right_coverage) ?? 0,
    kind: stringOf(value.kind) ?? "",
  };
}

function parseSuggestionGroup(value: unknown): SheetSuggestions | null {
  if (!isRecord(value) || typeof value.sheet_name !== "string") return null;
  const suggestions = arrayOf(value.suggestions).map(parseSuggestion);
  if (suggestions.some((suggestion) => suggestion === null)) return null;
  return { sheet_name: value.sheet_name, suggestions: suggestions as Suggestion[] };
}

function parseLatestAttempt(value: unknown): AssistLatestAttempt | null | undefined {
  if (value === null) return null;
  if (!isRecord(value) || typeof value.status !== "string") return undefined;
  const attempt = numberOf(value.attempt_number);
  if (attempt === null) return undefined;
  const failure = nullableString(value.failure_code);
  if (failure === undefined) return undefined;
  return { attempt_number: attempt, status: value.status, failure_code: failure };
}

function parseAssistSuggestion(value: unknown): AssistSuggestion | null {
  if (!isRecord(value)) return null;
  if (
    typeof value.sheet_name !== "string" ||
    typeof value.source_field !== "string" ||
    typeof value.canonical_entity !== "string" ||
    typeof value.canonical_field !== "string" ||
    typeof value.suggestion_kind !== "string" ||
    typeof value.disposition !== "string" ||
    typeof value.review_required !== "boolean" ||
    typeof value.current !== "boolean"
  ) {
    return null;
  }
  const confidence = numberOf(value.confidence);
  const modelConfidence = numberOf(value.model_confidence);
  if (confidence === null || modelConfidence === null) return null;
  const origin = nullableString(value.origin);
  if (origin === undefined) return null;
  const alternatives = arrayOf(value.alternatives).map(parseAssistAlternative);
  if (alternatives.some((alternative) => alternative === null)) return null;
  return {
    sheet_name: value.sheet_name,
    source_field: value.source_field,
    canonical_entity: value.canonical_entity,
    canonical_field: value.canonical_field,
    suggestion_kind: value.suggestion_kind,
    disposition: value.disposition,
    confidence,
    model_confidence: modelConfidence,
    review_required: value.review_required,
    current: value.current,
    alternatives: alternatives as AssistAlternative[],
    origin,
  };
}

function parseAssistAlternative(value: unknown): AssistAlternative | null {
  if (!isRecord(value) || typeof value.canonical_field !== "string" || typeof value.reason !== "string") return null;
  return { canonical_field: value.canonical_field, reason: value.reason };
}

function parseSuggestion(value: unknown): Suggestion | null {
  if (!isRecord(value) || typeof value.source_field !== "string" || typeof value.disposition !== "string") {
    return null;
  }
  if (typeof value.confidence !== "number" || !Number.isFinite(value.confidence)) return null;
  if (typeof value.review_band !== "string") return null;
  return {
    source_field: value.source_field,
    canonical_entity: stringOf(value.canonical_entity),
    canonical_field: stringOf(value.canonical_field),
    confidence: value.confidence,
    review_band: value.review_band,
    explanation: arrayOf(value.explanation).filter((line): line is string => typeof line === "string"),
    transform: stringOf(value.transform),
    disposition: value.disposition,
  };
}

function parseSavedMapping(value: unknown): SavedMapping | null {
  if (!isRecord(value) || typeof value.sheet_name !== "string" || typeof value.source_field !== "string") {
    return null;
  }
  if (typeof value.disposition !== "string" || typeof value.origin !== "string") return null;
  const rank = numberOf(value.rank_score);
  if (rank === null) return null;
  return {
    sheet_name: value.sheet_name,
    source_field: value.source_field,
    canonical_entity: stringOf(value.canonical_entity),
    canonical_field: stringOf(value.canonical_field),
    disposition: value.disposition,
    transform: stringOf(value.transform),
    rank_score: rank,
    explanation: arrayOf(value.explanation).filter((line): line is string => typeof line === "string"),
    origin: value.origin,
  };
}

function parseProfile(value: unknown): MappingProfile | null {
  if (!isRecord(value) || typeof value.id !== "string" || typeof value.name !== "string") return null;
  return {
    id: value.id,
    name: value.name,
    version: numberOf(value.version) ?? 0,
    status: stringOf(value.status) ?? "",
    structural_fingerprint: stringOf(value.structural_fingerprint) ?? "",
    schema_version: stringOf(value.schema_version) ?? "",
    current: value.current === true,
    created_at: stringOf(value.created_at) ?? "",
  };
}

function isDrift(value: unknown): value is DriftItem {
  return isRecord(value) && typeof value.kind === "string";
}

function numberRecord(value: unknown): Record<string, number> {
  if (!isRecord(value)) return {};
  const result: Record<string, number> = {};
  for (const [key, entry] of Object.entries(value)) {
    if (typeof entry === "number") result[key] = entry;
  }
  return result;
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

function nullableNumber(value: unknown): number | null | undefined {
  if (value === null) return null;
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}
