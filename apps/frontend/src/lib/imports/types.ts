export type ColumnProfile = {
  source_name: string;
  ordinal: number;
  inferred_type: string | null;
  null_count: number;
  null_ratio: number;
  distinct_count: number;
  distinct_ratio: number;
  min_value: string | null;
  max_value: string | null;
  date_formats: Record<string, number>;
  currencies: Record<string, number>;
  sample_values: string[];
  pattern_tags: string[];
};

export type RelationshipCandidate = {
  left_column: string;
  right_column: string;
  right_sheet: string;
  overlap_count: number;
  left_coverage: number;
  right_coverage: number;
  kind: string;
};

export type SheetView = {
  name: string;
  header_row: number;
  row_count: number;
  column_count: number;
  classified_entity: string | null;
  classification_rank: number;
  columns: ColumnProfile[];
  relationship_candidates: RelationshipCandidate[];
};

export type DiscoveredSheet = SheetView & {
  explanation: string[];
};

export type DriftItem = {
  kind: string;
  sheet_name?: string | null;
  source_field?: string | null;
  other_field?: string | null;
  previous_value?: string | null;
  current_value?: string | null;
};

export type ImportCreated = {
  job_id: string;
  status: string;
  filename: string;
  sha256: string;
  size: number;
  media_type: string;
  structural_fingerprint: string;
  mapping_profile_id: string | null;
  fingerprint_matches: boolean | null;
  sheets: DiscoveredSheet[];
  saved_mappings: unknown[];
  drift: DriftItem[];
};

export type ImportJob = {
  id: string;
  status: string;
  filename: string;
  sha256: string;
  mapping_revision: number;
  mapping_profile_id: string | null;
  allow_partial: boolean;
  sheet_count: number;
  row_count: number;
  column_count: number;
  candidate_count: number;
  created_at: string;
};

export type SheetList = {
  job_id: string;
  sheets: SheetView[];
};

export type MappingProfile = {
  id: string;
  name: string;
  version: number;
  status: string;
  structural_fingerprint: string;
  schema_version: string;
  current: boolean;
  created_at: string;
};

export type RememberedImport = {
  jobId: string;
  explanations: Record<string, string[]>;
  drift: DriftItem[];
  fingerprintMatches: boolean | null;
  savedMappingCount: number;
};

export type Suggestion = {
  source_field: string;
  canonical_entity: string | null;
  canonical_field: string | null;
  confidence: number;
  review_band: string;
  explanation: string[];
  transform: string | null;
  disposition: string;
};

export type SheetSuggestions = {
  sheet_name: string;
  suggestions: Suggestion[];
};

export type SuggestionList = {
  job_id: string;
  suggestions: SheetSuggestions[];
};

export type SavedMapping = {
  sheet_name: string;
  source_field: string;
  canonical_entity: string | null;
  canonical_field: string | null;
  disposition: string;
  transform: string | null;
  rank_score: number;
  explanation: string[];
  origin: string;
};

export type MappingConfirmed = {
  job_id: string;
  status: string;
  mapping_revision: number;
  mapping_profile_id: string;
  allow_partial: boolean;
  mappings: SavedMapping[];
};

export type AssistAlternative = {
  canonical_field: string;
  reason: string;
};

export type AssistLatestAttempt = {
  attempt_number: number;
  status: string;
  failure_code: string | null;
};

export type AssistSuggestion = {
  sheet_name: string;
  source_field: string;
  canonical_entity: string;
  canonical_field: string;
  suggestion_kind: string;
  disposition: string;
  confidence: number;
  model_confidence: number;
  review_required: boolean;
  current: boolean;
  alternatives: AssistAlternative[];
  origin: string | null;
};

export type MappingAssist = {
  job_id: string;
  run_id: string;
  attempt_number: number;
  status: string;
  current: boolean;
  failure_code: string | null;
  context_sha256: string;
  schema_version: string;
  structural_fingerprint: string;
  saved_profile_id: string | null;
  saved_profile_version: number | null;
  provider: string;
  model: string;
  prompt_version: string;
  reused: boolean;
  latest_attempt: AssistLatestAttempt | null;
  suggestions: AssistSuggestion[];
};
