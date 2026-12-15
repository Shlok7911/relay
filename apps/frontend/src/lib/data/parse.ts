export type DatasetSummary = {
  id: string;
  name: string;
  status: string;
  filename: string;
  file_type: string;
  file_size: number;
  version_id: string;
  version_number: number;
  sheet_count: number;
  row_count: number;
  column_count: number;
  error_count: number;
  warning_count: number;
  error_detail: string | null;
  uploaded_at: string;
};

export type DatasetVersion = {
  id: string;
  version_number: number;
  filename: string;
  file_type: string;
  content_type: string;
  file_size: number;
  checksum: string;
  status: string;
  is_current: boolean;
  sheet_count: number;
  row_count: number;
  column_count: number;
  error_count: number;
  warning_count: number;
  error_detail: string | null;
  uploaded_at: string;
};

export type DatasetDetail = {
  id: string;
  name: string;
  created_at: string;
  updated_at: string;
  versions: DatasetVersion[];
};

export type RoleOption = { name: string; label: string };

export type RoleCandidate = { role: string; label: string | null; confidence: number };

export type DatasetColumn = {
  id: string;
  source_name: string;
  ordinal: number;
  inferred_type: string;
  semantic_role: string | null;
  semantic_label: string | null;
  semantic_confidence: number | null;
  semantic_origin: string;
  validation_status: string;
  null_count: number;
  distinct_count: number;
  duplicate_count: number;
  sample_values: string[];
  min_value: string | null;
  max_value: string | null;
  candidates: RoleCandidate[];
};

export type DatasetTable = {
  id: string;
  name: string;
  position: number;
  row_count: number;
  column_count: number;
  blank_row_count: number;
  is_empty: boolean;
  suggested_domain: string | null;
  suggested_domain_label: string | null;
  domain_confidence: number | null;
  columns: DatasetColumn[];
};

export type DatasetSchema = {
  dataset_id: string;
  version_id: string;
  roles: RoleOption[];
  tables: DatasetTable[];
};

export type DatasetIssue = {
  id: string;
  severity: string;
  code: string;
  message: string;
  table_id: string | null;
  table_name: string | null;
  column_id: string | null;
  column_name: string | null;
  row_index: number | null;
  source_row: number | null;
  source_value: string | null;
};

export type IssueList = { dataset_id: string; version_id: string; issues: DatasetIssue[] };

export type RecordRow = { row_index: number; source_row: number; values: string[] };

export type RecordPage = {
  dataset_id: string;
  version_id: string;
  table_id: string;
  table_name: string;
  total: number;
  limit: number;
  offset: number;
  columns: string[];
  rows: RecordRow[];
};

export type ColumnCorrection = {
  column: DatasetColumn;
  status: string;
  error_count: number;
  warning_count: number;
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function parseDatasetList(value: unknown): DatasetSummary[] | null {
  if (!isRecord(value) || !Array.isArray(value.datasets)) return null;
  const datasets: DatasetSummary[] = [];
  for (const item of value.datasets) {
    const dataset = parseDatasetSummary(item);
    if (!dataset) return null;
    datasets.push(dataset);
  }
  return datasets;
}

export function parseDatasetSummary(value: unknown): DatasetSummary | null {
  if (!isRecord(value) || !isUuid(value.id) || !isUuid(value.version_id)) return null;
  if (!isText(value.name) || !isText(value.status) || !isText(value.filename) || !isText(value.file_type)) return null;
  if (!isCount(value.file_size) || !isCount(value.version_number) || !isCount(value.sheet_count)) return null;
  if (!isCount(value.row_count) || !isCount(value.column_count)) return null;
  if (!isCount(value.error_count) || !isCount(value.warning_count) || !isText(value.uploaded_at)) return null;
  if (value.error_detail !== null && !isText(value.error_detail)) return null;
  return {
    id: value.id,
    name: value.name,
    status: value.status,
    filename: value.filename,
    file_type: value.file_type,
    file_size: value.file_size,
    version_id: value.version_id,
    version_number: value.version_number,
    sheet_count: value.sheet_count,
    row_count: value.row_count,
    column_count: value.column_count,
    error_count: value.error_count,
    warning_count: value.warning_count,
    error_detail: value.error_detail,
    uploaded_at: value.uploaded_at,
  };
}

export function parseDatasetDetail(value: unknown): DatasetDetail | null {
  if (!isRecord(value) || !isUuid(value.id) || !isText(value.name)) return null;
  if (!isText(value.created_at) || !isText(value.updated_at) || !Array.isArray(value.versions)) return null;
  const versions: DatasetVersion[] = [];
  for (const item of value.versions) {
    const version = parseVersion(item);
    if (!version) return null;
    versions.push(version);
  }
  return { id: value.id, name: value.name, created_at: value.created_at, updated_at: value.updated_at, versions };
}

export function parseSchema(value: unknown): DatasetSchema | null {
  if (!isRecord(value) || !isUuid(value.dataset_id) || !isUuid(value.version_id)) return null;
  if (!Array.isArray(value.roles) || !Array.isArray(value.tables)) return null;
  const roles: RoleOption[] = [];
  for (const item of value.roles) {
    if (!isRecord(item) || !isText(item.name) || !isText(item.label)) return null;
    roles.push({ name: item.name, label: item.label });
  }
  const tables: DatasetTable[] = [];
  for (const item of value.tables) {
    const table = parseTable(item);
    if (!table) return null;
    tables.push(table);
  }
  return { dataset_id: value.dataset_id, version_id: value.version_id, roles, tables };
}

export function parseIssueList(value: unknown): IssueList | null {
  if (!isRecord(value) || !isUuid(value.dataset_id) || !isUuid(value.version_id) || !Array.isArray(value.issues)) {
    return null;
  }
  const issues: DatasetIssue[] = [];
  for (const item of value.issues) {
    const issue = parseIssue(item);
    if (!issue) return null;
    issues.push(issue);
  }
  return { dataset_id: value.dataset_id, version_id: value.version_id, issues };
}

export function parseRecordPage(value: unknown): RecordPage | null {
  if (!isRecord(value) || !isUuid(value.dataset_id) || !isUuid(value.version_id) || !isUuid(value.table_id)) return null;
  if (!isText(value.table_name) || !isCount(value.total) || !isCount(value.limit) || !isCount(value.offset)) return null;
  if (!Array.isArray(value.columns) || !value.columns.every(isText)) return null;
  if (!Array.isArray(value.rows)) return null;
  const rows: RecordRow[] = [];
  for (const item of value.rows) {
    if (!isRecord(item) || !isCount(item.row_index) || !isCount(item.source_row) || !Array.isArray(item.values)) return null;
    if (!item.values.every((cell) => typeof cell === "string")) return null;
    rows.push({ row_index: item.row_index, source_row: item.source_row, values: item.values });
  }
  return {
    dataset_id: value.dataset_id,
    version_id: value.version_id,
    table_id: value.table_id,
    table_name: value.table_name,
    total: value.total,
    limit: value.limit,
    offset: value.offset,
    columns: value.columns,
    rows,
  };
}

export function parseColumnCorrection(value: unknown): ColumnCorrection | null {
  if (!isRecord(value) || !isText(value.status) || !isCount(value.error_count) || !isCount(value.warning_count)) return null;
  const column = parseColumn(value.column);
  if (!column) return null;
  return { column, status: value.status, error_count: value.error_count, warning_count: value.warning_count };
}

export function datasetStatusLabel(status: string): string {
  if (status === "ready") return "Ready";
  if (status === "failed") return "Failed";
  if (status === "processing") return "Processing";
  if (status === "profiling") return "Profiling";
  if (status === "validating") return "Validating";
  return status;
}

export function formatConfidence(value: number | null): string {
  if (value === null) return "—";
  return `${Math.round(value * 100)}%`;
}

export function formatRange(min: string | null, max: string | null): string {
  if (!min && !max) return "—";
  if (min === max) return min ?? "—";
  return `${min ?? "—"} – ${max ?? "—"}`;
}

function parseVersion(value: unknown): DatasetVersion | null {
  if (!isRecord(value) || !isUuid(value.id) || !isCount(value.version_number)) return null;
  if (!isText(value.filename) || !isText(value.file_type) || !isText(value.content_type)) return null;
  if (!isCount(value.file_size) || !isText(value.checksum) || !isText(value.status) || typeof value.is_current !== "boolean") {
    return null;
  }
  if (!isCount(value.sheet_count) || !isCount(value.row_count) || !isCount(value.column_count)) return null;
  if (!isCount(value.error_count) || !isCount(value.warning_count) || !isText(value.uploaded_at)) return null;
  if (value.error_detail !== null && !isText(value.error_detail)) return null;
  return {
    id: value.id,
    version_number: value.version_number,
    filename: value.filename,
    file_type: value.file_type,
    content_type: value.content_type,
    file_size: value.file_size,
    checksum: value.checksum,
    status: value.status,
    is_current: value.is_current,
    sheet_count: value.sheet_count,
    row_count: value.row_count,
    column_count: value.column_count,
    error_count: value.error_count,
    warning_count: value.warning_count,
    error_detail: value.error_detail,
    uploaded_at: value.uploaded_at,
  };
}

function parseTable(value: unknown): DatasetTable | null {
  if (!isRecord(value) || !isUuid(value.id) || !isText(value.name) || !isCount(value.position)) return null;
  if (!isCount(value.row_count) || !isCount(value.column_count) || !isCount(value.blank_row_count)) return null;
  if (typeof value.is_empty !== "boolean" || !Array.isArray(value.columns)) return null;
  if (value.suggested_domain !== null && !isText(value.suggested_domain)) return null;
  if (value.suggested_domain_label !== null && !isText(value.suggested_domain_label)) return null;
  if (value.domain_confidence !== null && typeof value.domain_confidence !== "number") return null;
  const columns: DatasetColumn[] = [];
  for (const item of value.columns) {
    const column = parseColumn(item);
    if (!column) return null;
    columns.push(column);
  }
  return {
    id: value.id,
    name: value.name,
    position: value.position,
    row_count: value.row_count,
    column_count: value.column_count,
    blank_row_count: value.blank_row_count,
    is_empty: value.is_empty,
    suggested_domain: value.suggested_domain,
    suggested_domain_label: value.suggested_domain_label,
    domain_confidence: typeof value.domain_confidence === "number" ? value.domain_confidence : null,
    columns,
  };
}

function parseColumn(value: unknown): DatasetColumn | null {
  if (!isRecord(value) || !isUuid(value.id) || !isText(value.source_name) || !isCount(value.ordinal)) return null;
  if (!isText(value.inferred_type) || !isText(value.semantic_origin) || !isText(value.validation_status)) return null;
  if (value.semantic_role !== null && !isText(value.semantic_role)) return null;
  if (value.semantic_label !== null && !isText(value.semantic_label)) return null;
  if (value.semantic_confidence !== null && typeof value.semantic_confidence !== "number") return null;
  if (!isCount(value.null_count) || !isCount(value.distinct_count) || !isCount(value.duplicate_count)) return null;
  if (!Array.isArray(value.sample_values) || !value.sample_values.every(isText)) return null;
  if (value.min_value !== null && typeof value.min_value !== "string") return null;
  if (value.max_value !== null && typeof value.max_value !== "string") return null;
  if (!Array.isArray(value.candidates)) return null;
  const candidates: RoleCandidate[] = [];
  for (const item of value.candidates) {
    if (!isRecord(item) || !isText(item.role) || typeof item.confidence !== "number") return null;
    if (item.label !== null && !isText(item.label)) return null;
    candidates.push({ role: item.role, label: item.label, confidence: item.confidence });
  }
  return {
    id: value.id,
    source_name: value.source_name,
    ordinal: value.ordinal,
    inferred_type: value.inferred_type,
    semantic_role: value.semantic_role,
    semantic_label: value.semantic_label,
    semantic_confidence: typeof value.semantic_confidence === "number" ? value.semantic_confidence : null,
    semantic_origin: value.semantic_origin,
    validation_status: value.validation_status,
    null_count: value.null_count,
    distinct_count: value.distinct_count,
    duplicate_count: value.duplicate_count,
    sample_values: value.sample_values,
    min_value: value.min_value,
    max_value: value.max_value,
    candidates,
  };
}

function parseIssue(value: unknown): DatasetIssue | null {
  if (!isRecord(value) || !isUuid(value.id) || !isText(value.severity) || !isText(value.code) || !isText(value.message)) {
    return null;
  }
  if (value.table_id !== null && !isUuid(value.table_id)) return null;
  if (value.table_name !== null && !isText(value.table_name)) return null;
  if (value.column_id !== null && !isUuid(value.column_id)) return null;
  if (value.column_name !== null && !isText(value.column_name)) return null;
  if (value.row_index !== null && !isCount(value.row_index)) return null;
  if (value.source_row !== null && !isCount(value.source_row)) return null;
  if (value.source_value !== null && typeof value.source_value !== "string") return null;
  return {
    id: value.id,
    severity: value.severity,
    code: value.code,
    message: value.message,
    table_id: value.table_id,
    table_name: value.table_name,
    column_id: value.column_id,
    column_name: value.column_name,
    row_index: value.row_index,
    source_row: value.source_row,
    source_value: value.source_value,
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object";
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isUuid(value: unknown): value is string {
  return typeof value === "string" && UUID.test(value);
}

function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

export type HeadcountSource = {
  status: string;
  dataset_id: string | null;
  dataset_name: string | null;
  reason: string | null;
};

export type ReportingCurrency = {
  status: string;
  currency_code: string | null;
};

export type FxProviderCoverage = {
  name: string;
  rate_type: string;
  rate_types: string[];
  latest_observation: string | null;
  last_success_at: string | null;
  last_finished_at: string | null;
  last_status: string | null;
  last_error: string | null;
  currencies: string[];
  missing_pairs: string[];
  unsupported_currencies: string[];
};

export type FxCoverage = {
  providers: FxProviderCoverage[];
  preferred_provider: string;
  allow_fallback: boolean;
  policy_origin: string;
  default_valuation_purpose: string;
  allowed_rate_types: string[];
  allowed_valuation_purposes: string[];
  allow_triangulation: boolean;
  triangulation_status: string;
  triangulation_requirements: string[];
  allow_indicative: boolean;
  accounting_configured: boolean;
  settlement_configured: boolean;
};

export type CurrencyMetadata = {
  status: string;
  currency_code: string | null;
  provenance_type: string | null;
  source_reference: string | null;
  supplied_by: string | null;
  dataset_id: string;
  version_id: string;
  updated_at: string | null;
};

export function parseHeadcountSource(value: unknown): HeadcountSource | null {
  if (!isRecord(value) || !isText(value.status)) return null;
  if (value.dataset_id !== null && !isUuid(value.dataset_id)) return null;
  if (value.dataset_name !== null && typeof value.dataset_name !== "string") return null;
  if (value.reason !== null && typeof value.reason !== "string") return null;
  return {
    status: value.status,
    dataset_id: value.dataset_id,
    dataset_name: value.dataset_name,
    reason: value.reason,
  };
}

export function parseReportingCurrency(value: unknown): ReportingCurrency | null {
  if (!isRecord(value) || !isText(value.status)) return null;
  if (value.currency_code !== null && !isText(value.currency_code)) return null;
  return { status: value.status, currency_code: value.currency_code };
}

function optionalText(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function textList(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null;
  const items: string[] = [];
  for (const item of value) {
    if (typeof item !== "string") return null;
    items.push(item);
  }
  return items;
}

export function parseFxCoverage(value: unknown): FxCoverage | null {
  if (!isRecord(value) || !isText(value.preferred_provider) || !isText(value.policy_origin)) return null;
  if (typeof value.allow_fallback !== "boolean" || !Array.isArray(value.providers)) return null;
  const providers: FxProviderCoverage[] = [];
  for (const item of value.providers) {
    if (!isRecord(item) || !isText(item.name) || !isText(item.rate_type)) return null;
    const currencies = textList(item.currencies);
    const missing = textList(item.missing_pairs);
    const unsupported = textList(item.unsupported_currencies);
    if (!currencies || !missing || !unsupported) return null;
    const rateTypes = textList(item.rate_types) ?? [item.rate_type];
    providers.push({
      name: item.name,
      rate_type: item.rate_type,
      rate_types: rateTypes,
      latest_observation: optionalText(item.latest_observation),
      last_success_at: optionalText(item.last_success_at),
      last_finished_at: optionalText(item.last_finished_at),
      last_status: optionalText(item.last_status),
      last_error: optionalText(item.last_error),
      currencies,
      missing_pairs: missing,
      unsupported_currencies: unsupported,
    });
  }
  return {
    providers,
    preferred_provider: value.preferred_provider,
    allow_fallback: value.allow_fallback,
    policy_origin: value.policy_origin,
    default_valuation_purpose:
      typeof value.default_valuation_purpose === "string" ? value.default_valuation_purpose : "management_reporting",
    allowed_rate_types: textList(value.allowed_rate_types) ?? ["reference", "official_buy"],
    allowed_valuation_purposes:
      textList(value.allowed_valuation_purposes) ?? ["informational", "management_reporting", "financial_reporting"],
    allow_triangulation: value.allow_triangulation === true,
    triangulation_status: typeof value.triangulation_status === "string" ? value.triangulation_status : "prohibited",
    triangulation_requirements: textList(value.triangulation_requirements) ?? [],
    allow_indicative: value.allow_indicative !== false,
    accounting_configured: value.accounting_configured === true,
    settlement_configured: value.settlement_configured === true,
  };
}

export function parseCurrencyMetadata(value: unknown): CurrencyMetadata | null {
  if (!isRecord(value) || !isText(value.status) || !isUuid(value.dataset_id) || !isUuid(value.version_id)) return null;
  if (value.currency_code !== null && !isText(value.currency_code)) return null;
  if (value.provenance_type !== null && !isText(value.provenance_type)) return null;
  if (value.source_reference !== null && typeof value.source_reference !== "string") return null;
  if (value.supplied_by !== null && typeof value.supplied_by !== "string") return null;
  if (value.updated_at !== null && !isText(value.updated_at)) return null;
  return {
    status: value.status,
    currency_code: value.currency_code,
    provenance_type: value.provenance_type,
    source_reference: value.source_reference,
    supplied_by: value.supplied_by,
    dataset_id: value.dataset_id,
    version_id: value.version_id,
    updated_at: value.updated_at,
  };
}
