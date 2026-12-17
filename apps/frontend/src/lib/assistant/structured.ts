export type DatasetAvailability = "queryable" | "failed" | "processing" | "empty";

export type DatasetStatusItem = {
  dataset_id: string;
  dataset_name: string;
  availability: DatasetAvailability;
  version_id: string | null;
  version_number: number | null;
  filename: string | null;
  status: string;
  error_detail: string | null;
  error_count: number;
  warning_count: number;
  reason: string;
};

export type DatasetSourceRef = {
  dataset_id: string;
  dataset_name: string;
  version_id: string;
  version_number: number;
  table_id: string;
  table_name: string;
  filename: string;
};

export type ColumnRef = {
  table_id: string;
  table_name: string;
  column_id: string;
  source_name: string;
  semantic_role: string | null;
  inferred_type: string;
  validation_status: string;
};

export type ResultColumn = {
  key: string;
  label: string;
  data_type: string;
  semantic_role: string | null;
  is_aggregation: boolean;
};

export type AggregationDetail = {
  alias: string;
  label: string;
  function: string;
  table_id: string;
  table_name: string;
  column_id: string | null;
  column_name: string | null;
  value: unknown;
  currency: string | null;
  excluded_count: number;
};

export type ExclusionSummary = {
  invalid_numeric: number;
  invalid_date: number;
  invalid_boolean: number;
  formula_cells: number;
  null_or_empty: number;
  missing_currency: number;
  ambiguous_currency: number;
  invalid_currency: number;
  conflicting_currency: number;
  missing_fx_rate: number;
  total_excluded: number;
};

export type ExecutionMetadata = {
  duration_ms: number;
  read_only: boolean;
  statement_timeout_ms: number;
  row_limit: number;
  truncated: boolean;
  dataset_counts: Record<string, number>;
};

export type StructuredQueryStatus = "answered" | "clarification_needed" | "unsupported" | "no_data";

export type StructuredQueryResult = {
  status: StructuredQueryStatus;
  question: string;
  interpreted_intent: string | null;
  answer: string;
  clarification_question: string | null;
  clarification_options: string[];
  datasets_used: DatasetSourceRef[];
  columns_used: ColumnRef[];
  applied_filters: string[];
  aggregations: AggregationDetail[];
  columns: ResultColumn[];
  rows: Record<string, unknown>[];
  row_count: number;
  matched_record_count: number;
  total_row_count: number | null;
  warnings: string[];
  exclusions: ExclusionSummary;
  dataset_statuses: DatasetStatusItem[];
  execution: ExecutionMetadata;
  comparison: FinancialComparison | null;
  conversion: ConversionProvenance | null;
  valuation: ValuationOutcome | null;
};

const VALID_STATUSES = new Set<StructuredQueryStatus>([
  "answered",
  "clarification_needed",
  "unsupported",
  "no_data",
]);

const VALID_AVAILABILITIES = new Set<DatasetAvailability>([
  "queryable",
  "failed",
  "processing",
  "empty",
]);

export function parseStructuredQueryResponse(value: unknown): StructuredQueryResult | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (typeof record.status !== "string" || !VALID_STATUSES.has(record.status as StructuredQueryStatus)) {
    return null;
  }
  if (typeof record.question !== "string" || typeof record.answer !== "string" || !record.answer.trim()) {
    return null;
  }

  const execution = parseExecution(record.execution);
  if (!execution) return null;

  return {
    status: record.status as StructuredQueryStatus,
    question: record.question,
    interpreted_intent:
      typeof record.interpreted_intent === "string" && record.interpreted_intent.trim()
        ? record.interpreted_intent.trim()
        : null,
    answer: record.answer,
    clarification_question:
      typeof record.clarification_question === "string" && record.clarification_question.trim()
        ? record.clarification_question.trim()
        : null,
    clarification_options: parseStrings(record.clarification_options),
    datasets_used: parseDatasetsUsed(record.datasets_used),
    columns_used: parseColumnsUsed(record.columns_used),
    applied_filters: parseStrings(record.applied_filters),
    aggregations: parseAggregations(record.aggregations),
    columns: parseResultColumns(record.columns),
    rows: parseRows(record.rows),
    row_count: asNonNegInt(record.row_count),
    matched_record_count: asNonNegInt(record.matched_record_count),
    total_row_count: typeof record.total_row_count === "number" ? asNonNegInt(record.total_row_count) : null,
    warnings: parseStrings(record.warnings),
    exclusions: parseExclusions(record.exclusions),
    dataset_statuses: parseDatasetStatuses(record.dataset_statuses),
    execution,
    comparison: parseFinancialComparison(record.comparison),
    conversion: parseConversion(record.conversion),
    valuation: parseValuation(record.valuation),
  };
}

export function formatMetricValue(value: unknown, currency: string | null): string {
  if (value === null || value === undefined) return "—";
  let formatted: string;
  if (typeof value === "number" && Number.isFinite(value)) {
    formatted = Number.isInteger(value)
      ? value.toLocaleString("en-US")
      : value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  } else {
    formatted = String(value);
  }
  return currency ? `${currency} ${formatted}` : formatted;
}

export function visibleResultColumns<T extends { key: string }>(
  columns: T[],
  comparison: FinancialComparison | null,
): T[] {
  if (comparison && !comparison.variance_calculated) {
    return columns.filter((column) => column.key !== "variance" && column.key !== "variance_percent");
  }
  return columns;
}

export function singlePeriodLabel(filters: string[]): string | null {
  const years: string[] = [];
  for (const filter of filters) {
    for (const match of filter.matchAll(/\b((?:19|20)\d{2})\b/g)) {
      if (!years.includes(match[1])) years.push(match[1]);
    }
  }
  return years.length === 1 ? years[0] : null;
}

export function displayedCellValue(
  key: string,
  value: unknown,
  dataType: string,
  appliedFilters: string[] = [],
): string {
  const formatted = formatCellValue(value, dataType);
  if (key !== "period" || formatted !== "—") return formatted;
  return singlePeriodLabel(appliedFilters) ?? formatted;
}

export function formatCellValue(value: unknown, dataType: string): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if ((dataType === "date" || dataType === "datetime") && typeof value === "string") {
    const iso = /^(\d{4}-\d{2}-\d{2})/.exec(value);
    if (iso) return iso[1];
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    if (dataType === "integer" || Number.isInteger(value)) {
      return value.toLocaleString("en-US");
    }
    return value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  return String(value);
}

export function parseStructuredEvidence(value: unknown): StructuredEvidence | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  const sources = parseStructuredSources(record.sources);
  return {
    status: typeof record.status === "string" ? record.status : "unsupported",
    interpreted_intent:
      typeof record.interpreted_intent === "string" && record.interpreted_intent.trim()
        ? record.interpreted_intent.trim()
        : null,
    sources,
    columns_used: parseColumnsUsed(record.columns_used),
    applied_filters: parseStrings(record.applied_filters),
    aggregations: parseAggregations(record.aggregations),
    result_columns: parseResultColumns(record.result_columns ?? record.columns),
    rows: parseRows(record.rows),
    row_count: asNonNegInt(record.row_count),
    matched_record_count: asNonNegInt(record.matched_record_count),
    total_row_count: typeof record.total_row_count === "number" ? asNonNegInt(record.total_row_count) : null,
    excluded_record_count: asNonNegInt(record.excluded_record_count),
    warnings: parseStrings(record.warnings),
    exclusions: parseExclusions(record.exclusions),
    dataset_statuses: parseDatasetStatuses(record.dataset_statuses),
    clarification_question:
      typeof record.clarification_question === "string" && record.clarification_question.trim()
        ? record.clarification_question.trim()
        : null,
    clarification_options: parseStrings(record.clarification_options),
    comparison: parseFinancialComparison(record.comparison),
  };
}

function parseValuation(value: unknown): ValuationOutcome | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (typeof record.outcome !== "string" || typeof record.purpose !== "string") return null;
  return {
    outcome: record.outcome,
    purpose: record.purpose,
    indicative: record.indicative === true,
    derived: record.derived === true,
    direct: record.direct !== false,
    suitable: record.suitable === true,
    missing: typeof record.missing === "string" ? record.missing : "",
  };
}

function parseConversion(value: unknown): ConversionProvenance | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (record.mode !== "historical" && record.mode !== "current") return null;
  if (typeof record.target_currency !== "string" || typeof record.provider !== "string") return null;
  const breakdown: ConversionBreakdown[] = [];
  if (Array.isArray(record.original_breakdown)) {
    for (const item of record.original_breakdown) {
      if (!item || typeof item !== "object") continue;
      const row = item as Record<string, unknown>;
      if (typeof row.currency !== "string" || typeof row.original_amount !== "string") continue;
      breakdown.push({
        currency: row.currency,
        original_amount: row.original_amount,
        converted_amount: typeof row.converted_amount === "string" ? row.converted_amount : null,
        excluded: row.excluded === true,
        limitation: typeof row.limitation === "string" ? row.limitation : null,
      });
    }
  }
  return {
    mode: record.mode,
    target_currency: record.target_currency,
    provider: record.provider,
    rate_type: typeof record.rate_type === "string" ? record.rate_type : "reference",
    rounding_policy: typeof record.rounding_policy === "string" ? record.rounding_policy : "half_up",
    date_basis: typeof record.date_basis === "string" ? record.date_basis : null,
    used_workspace_default: record.used_workspace_default === true,
    original_breakdown: breakdown,
    missing_rate_currencies: parseStrings(record.missing_rate_currencies),
    source_row_count: asNonNegInt(record.source_row_count),
    converted_row_count: asNonNegInt(record.converted_row_count),
    excluded_row_count: asNonNegInt(record.excluded_row_count),
    providers: parseStrings(record.providers),
    complete: record.complete === true,
    fallback_used: record.fallback_used === true,
    observation_start: typeof record.observation_start === "string" ? record.observation_start : null,
    observation_end: typeof record.observation_end === "string" ? record.observation_end : null,
    valuation_purpose: typeof record.valuation_purpose === "string" ? record.valuation_purpose : null,
    suitability: typeof record.suitability === "string" ? record.suitability : null,
    indicative: record.indicative === true,
    derived: record.derived === true,
    direct: record.direct !== false,
    suitable_for_purpose: record.suitable_for_purpose !== false,
  };
}

function parseFinancialComparison(value: unknown): FinancialComparison | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  const mode = record.mode;
  if (mode !== "aligned" && mode !== "side_by_side" && mode !== "unavailable") return null;
  if (typeof record.reason !== "string" || !record.reason.trim()) return null;
  return {
    mode,
    comparable: record.comparable === true,
    variance_calculated: record.variance_calculated === true,
    reason: record.reason,
    sign_convention: typeof record.sign_convention === "string" ? record.sign_convention : null,
    left_metric: typeof record.left_metric === "string" ? record.left_metric : "",
    right_metric: typeof record.right_metric === "string" ? record.right_metric : "",
    left_dataset: typeof record.left_dataset === "string" ? record.left_dataset : "",
    right_dataset: typeof record.right_dataset === "string" ? record.right_dataset : "",
    left_date_dimension: typeof record.left_date_dimension === "string" ? record.left_date_dimension : "",
    right_date_dimension: typeof record.right_date_dimension === "string" ? record.right_date_dimension : "",
  };
}

export type StructuredSource = {
  dataset_id: string;
  dataset_name: string;
  version_id: string | null;
  version_number: number | null;
  table_id: string | null;
  table_name: string | null;
  filename: string | null;
};

export type ConversionBreakdown = {
  currency: string;
  original_amount: string;
  converted_amount: string | null;
  excluded: boolean;
  limitation: string | null;
};

export type ConversionProvenance = {
  mode: "historical" | "current";
  target_currency: string;
  provider: string;
  rate_type: string;
  rounding_policy: string;
  date_basis: string | null;
  used_workspace_default: boolean;
  original_breakdown: ConversionBreakdown[];
  missing_rate_currencies: string[];
  source_row_count: number;
  converted_row_count: number;
  excluded_row_count: number;
  providers: string[];
  complete: boolean;
  fallback_used: boolean;
  observation_start: string | null;
  observation_end: string | null;
  valuation_purpose: string | null;
  suitability: string | null;
  indicative: boolean;
  derived: boolean;
  direct: boolean;
  suitable_for_purpose: boolean;
};

export type ValuationOutcome = {
  outcome: string;
  purpose: string;
  indicative: boolean;
  derived: boolean;
  direct: boolean;
  suitable: boolean;
  missing: string;
};

export type FinancialComparison = {
  mode: "aligned" | "side_by_side" | "unavailable";
  comparable: boolean;
  variance_calculated: boolean;
  reason: string;
  sign_convention: string | null;
  left_metric: string;
  right_metric: string;
  left_dataset: string;
  right_dataset: string;
  left_date_dimension: string;
  right_date_dimension: string;
};

export type StructuredEvidence = {
  status: string;
  interpreted_intent: string | null;
  sources: StructuredSource[];
  columns_used: ColumnRef[];
  applied_filters: string[];
  aggregations: AggregationDetail[];
  result_columns: ResultColumn[];
  rows: Record<string, unknown>[];
  row_count: number;
  matched_record_count: number;
  total_row_count: number | null;
  excluded_record_count: number;
  warnings: string[];
  exclusions: ExclusionSummary;
  dataset_statuses: DatasetStatusItem[];
  clarification_question: string | null;
  clarification_options: string[];
  comparison: FinancialComparison | null;
};

function parseStructuredSources(value: unknown): StructuredSource[] {
  if (!Array.isArray(value)) return [];
  const items: StructuredSource[] = [];
  for (const entry of value) {
    if (!entry || typeof entry !== "object") continue;
    const rec = entry as Record<string, unknown>;
    if (typeof rec.dataset_id !== "string" || !rec.dataset_id.trim()) continue;
    if (typeof rec.dataset_name !== "string" || !rec.dataset_name.trim()) continue;
    items.push({
      dataset_id: rec.dataset_id,
      dataset_name: rec.dataset_name,
      version_id: typeof rec.version_id === "string" ? rec.version_id : null,
      version_number: typeof rec.version_number === "number" ? asNonNegInt(rec.version_number) : null,
      table_id: typeof rec.table_id === "string" ? rec.table_id : null,
      table_name: typeof rec.table_name === "string" ? rec.table_name : null,
      filename: typeof rec.filename === "string" ? rec.filename : null,
    });
  }
  return items;
}

function parseStrings(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => (typeof item === "string" && item.trim() ? [item.trim()] : []));
}

function parseDatasetsUsed(value: unknown): DatasetSourceRef[] {
  if (!Array.isArray(value)) return [];
  const items: DatasetSourceRef[] = [];
  for (const entry of value) {
    if (!entry || typeof entry !== "object") continue;
    const rec = entry as Record<string, unknown>;
    if (
      typeof rec.dataset_id === "string" &&
      typeof rec.dataset_name === "string" &&
      typeof rec.version_id === "string" &&
      typeof rec.table_id === "string" &&
      typeof rec.table_name === "string"
    ) {
      items.push({
        dataset_id: rec.dataset_id,
        dataset_name: rec.dataset_name,
        version_id: rec.version_id,
        version_number: asNonNegInt(rec.version_number),
        table_id: rec.table_id,
        table_name: rec.table_name,
        filename: typeof rec.filename === "string" ? rec.filename : "",
      });
    }
  }
  return items;
}

function parseColumnsUsed(value: unknown): ColumnRef[] {
  if (!Array.isArray(value)) return [];
  const items: ColumnRef[] = [];
  for (const entry of value) {
    if (!entry || typeof entry !== "object") continue;
    const rec = entry as Record<string, unknown>;
    if (
      typeof rec.table_id === "string" &&
      typeof rec.table_name === "string" &&
      typeof rec.column_id === "string" &&
      typeof rec.source_name === "string"
    ) {
      items.push({
        table_id: rec.table_id,
        table_name: rec.table_name,
        column_id: rec.column_id,
        source_name: rec.source_name,
        semantic_role: typeof rec.semantic_role === "string" ? rec.semantic_role : null,
        inferred_type: typeof rec.inferred_type === "string" ? rec.inferred_type : "string",
        validation_status: typeof rec.validation_status === "string" ? rec.validation_status : "unresolved",
      });
    }
  }
  return items;
}

function parseResultColumns(value: unknown): ResultColumn[] {
  if (!Array.isArray(value)) return [];
  const items: ResultColumn[] = [];
  for (const entry of value) {
    if (!entry || typeof entry !== "object") continue;
    const rec = entry as Record<string, unknown>;
    if (typeof rec.key === "string" && typeof rec.label === "string") {
      items.push({
        key: rec.key,
        label: rec.label,
        data_type: typeof rec.data_type === "string" ? rec.data_type : "string",
        semantic_role: typeof rec.semantic_role === "string" ? rec.semantic_role : null,
        is_aggregation: Boolean(rec.is_aggregation),
      });
    }
  }
  return items;
}

function parseAggregations(value: unknown): AggregationDetail[] {
  if (!Array.isArray(value)) return [];
  const items: AggregationDetail[] = [];
  for (const entry of value) {
    if (!entry || typeof entry !== "object") continue;
    const rec = entry as Record<string, unknown>;
    if (
      typeof rec.alias === "string" &&
      typeof rec.label === "string" &&
      typeof rec.function === "string" &&
      typeof rec.table_id === "string" &&
      typeof rec.table_name === "string"
    ) {
      items.push({
        alias: rec.alias,
        label: rec.label,
        function: rec.function,
        table_id: rec.table_id,
        table_name: rec.table_name,
        column_id: typeof rec.column_id === "string" ? rec.column_id : null,
        column_name: typeof rec.column_name === "string" ? rec.column_name : null,
        value: rec.value ?? null,
        currency: typeof rec.currency === "string" ? rec.currency : null,
        excluded_count: asNonNegInt(rec.excluded_count),
      });
    }
  }
  return items;
}

function parseRows(value: unknown): Record<string, unknown>[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object");
}

function parseExclusions(value: unknown): ExclusionSummary {
  const rec = value && typeof value === "object" ? (value as Record<string, unknown>) : {};
  return {
    invalid_numeric: asNonNegInt(rec.invalid_numeric),
    invalid_date: asNonNegInt(rec.invalid_date),
    invalid_boolean: asNonNegInt(rec.invalid_boolean),
    formula_cells: asNonNegInt(rec.formula_cells),
    null_or_empty: asNonNegInt(rec.null_or_empty),
    missing_currency: asNonNegInt(rec.missing_currency),
    ambiguous_currency: asNonNegInt(rec.ambiguous_currency),
    invalid_currency: asNonNegInt(rec.invalid_currency),
    conflicting_currency: asNonNegInt(rec.conflicting_currency),
    missing_fx_rate: asNonNegInt(rec.missing_fx_rate),
    total_excluded: asNonNegInt(rec.total_excluded),
  };
}

function parseDatasetStatuses(value: unknown): DatasetStatusItem[] {
  if (!Array.isArray(value)) return [];
  const items: DatasetStatusItem[] = [];
  for (const entry of value) {
    if (!entry || typeof entry !== "object") continue;
    const rec = entry as Record<string, unknown>;
    if (
      typeof rec.dataset_id === "string" &&
      typeof rec.dataset_name === "string" &&
      typeof rec.availability === "string" &&
      VALID_AVAILABILITIES.has(rec.availability as DatasetAvailability)
    ) {
      items.push({
        dataset_id: rec.dataset_id,
        dataset_name: rec.dataset_name,
        availability: rec.availability as DatasetAvailability,
        version_id: typeof rec.version_id === "string" ? rec.version_id : null,
        version_number: typeof rec.version_number === "number" ? asNonNegInt(rec.version_number) : null,
        filename: typeof rec.filename === "string" ? rec.filename : null,
        status: typeof rec.status === "string" ? rec.status : "unknown",
        error_detail: typeof rec.error_detail === "string" ? rec.error_detail : null,
        error_count: asNonNegInt(rec.error_count),
        warning_count: asNonNegInt(rec.warning_count),
        reason: typeof rec.reason === "string" ? rec.reason : "",
      });
    }
  }
  return items;
}

function parseExecution(value: unknown): ExecutionMetadata | null {
  if (!value || typeof value !== "object") return null;
  const rec = value as Record<string, unknown>;
  if (typeof rec.duration_ms !== "number" || !Number.isFinite(rec.duration_ms)) return null;
  const counts: Record<string, number> = {};
  if (rec.dataset_counts && typeof rec.dataset_counts === "object") {
    for (const [key, val] of Object.entries(rec.dataset_counts as Record<string, unknown>)) {
      if (typeof val === "number" && Number.isFinite(val)) {
        counts[key] = val;
      }
    }
  }
  return {
    duration_ms: rec.duration_ms,
    read_only: rec.read_only !== false,
    statement_timeout_ms: asNonNegInt(rec.statement_timeout_ms),
    row_limit: asNonNegInt(rec.row_limit),
    truncated: Boolean(rec.truncated),
    dataset_counts: counts,
  };
}

function asNonNegInt(value: unknown): number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : 0;
}
