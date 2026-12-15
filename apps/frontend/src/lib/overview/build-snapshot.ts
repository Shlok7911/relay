import { formatDatasetLabel } from "@/lib/data/dataset-labels";
import type { DatasetSummary } from "@/lib/data/parse";
import type { HeadcountSource, ReportingCurrency } from "@/lib/data/parse";
import type { KnowledgeDocument } from "@/lib/knowledge/parse";
import type { StructuredQueryResult } from "@/lib/assistant/structured";
import { documentTypeLabel, formatCount, formatMoney, plural } from "@/lib/overview/format";
import type {
  BusinessInsight,
  ConnectedDataState,
  InsightRow,
  KnowledgeSnapshot,
  KpiMetric,
  OverviewSnapshot,
  OverviewWorkspace,
} from "@/lib/overview/types";

export const OVERVIEW_TAGLINE =
  "Relay helps this company understand connected business data, financial activity, and indexed knowledge.";

export const EXPENDITURE_BY_QUARTER_QUESTION = "Show transaction expenditure by quarter in 2025.";
export const EMPLOYEE_COUNT_QUESTION = "How many employees are in the company?";

type BuildSnapshotInput = {
  workspace: OverviewWorkspace;
  datasets: DatasetSummary[] | null;
  documents: KnowledgeDocument[] | null;
  headcount: HeadcountSource | null;
  reportingCurrency: ReportingCurrency | null;
  relationshipCount: number | null;
  expenditureQuery: StructuredQueryResult | null;
  employeeQuery: StructuredQueryResult | null;
  datasetsError?: string | null;
  documentsError?: string | null;
};

export function buildOverviewSnapshot(input: BuildSnapshotInput): OverviewSnapshot {
  const knowledgeMetric = buildKnowledgeMetric(input.documents, input.documentsError ?? null);
  const businessMetric = buildBusinessDataMetric(input.datasets, input.datasetsError ?? null);
  const workforce = buildWorkforceMetric(input.headcount, input.employeeQuery);
  const financial = buildFinancialMetric(input.expenditureQuery, input.reportingCurrency);
  const insights = buildInsights(input.expenditureQuery, input.reportingCurrency);
  const knowledgeSnapshot = buildKnowledgeSnapshot(input.documents, input.documentsError ?? null);
  const connectedData = buildConnectedData(
    input.datasets,
    input.datasetsError ?? null,
    input.relationshipCount,
  );

  return {
    workspace: input.workspace,
    tagline: OVERVIEW_TAGLINE,
    workforce,
    financial,
    businessData: businessMetric,
    knowledge: knowledgeMetric,
    insights,
    knowledgeSnapshot,
    connectedData,
  };
}

export function buildWorkforceMetric(
  headcount: HeadcountSource | null,
  employeeQuery: StructuredQueryResult | null,
): KpiMetric {
  if (!headcount) {
    return {
      status: "unavailable",
      detail: "Headcount source status could not be loaded.",
    };
  }
  if (headcount.status === "unconfigured") {
    return {
      status: "not_configured",
      detail:
        "No authoritative headcount source is configured. Set one in Data Explorer before showing workforce totals.",
    };
  }
  if (headcount.status === "unavailable") {
    return {
      status: "unavailable",
      detail: headcount.reason?.trim() || "The configured headcount source is not available.",
    };
  }
  if (headcount.status !== "configured") {
    return {
      status: "unavailable",
      detail: "Headcount source status was not recognised.",
    };
  }
  if (!employeeQuery) {
    return {
      status: "unavailable",
      detail: `Headcount source is ${headcount.dataset_name ?? "configured"}, but the employee count could not be retrieved.`,
    };
  }
  if (employeeQuery.status === "clarification_needed") {
    return {
      status: "not_configured",
      detail:
        employeeQuery.clarification_question?.trim() ||
        "More than one employee dataset can answer this, and no authoritative headcount source is configured.",
    };
  }
  if (employeeQuery.status !== "answered") {
    return {
      status: "unavailable",
      detail: employeeQuery.answer.trim() || "Employee count is not available from the structured query.",
    };
  }
  const count = readNumericAggregation(employeeQuery) ?? readNumericRowField(employeeQuery, [
    "employee_count",
    "count",
    "total",
    "value",
  ]);
  if (count === null) {
    return {
      status: "unavailable",
      detail: "The employee count response did not include a numeric total.",
    };
  }
  const sourceLabel = headcount.dataset_name
    ? formatDatasetLabel(headcount.dataset_name)
    : "configured headcount source";
  return {
    status: "ready",
    value: count,
    display: formatCount(count),
    unit: "employees",
    detail: `Authoritative headcount from ${sourceLabel}.`,
  };
}

export function buildFinancialMetric(
  expenditureQuery: StructuredQueryResult | null,
  reportingCurrency: ReportingCurrency | null,
): KpiMetric {
  if (!expenditureQuery) {
    return {
      status: "unavailable",
      detail: "Financial expenditure totals could not be loaded.",
    };
  }
  if (expenditureQuery.status !== "answered") {
    return {
      status: "unavailable",
      detail: expenditureQuery.answer.trim() || "Financial expenditure is not available.",
    };
  }

  const totals = currencyTotalsFromRows(expenditureQuery.rows, "total_amount");
  const currencies = [...totals.keys()].sort();
  if (currencies.length === 0) {
    return {
      status: "unavailable",
      detail: "No expenditure amounts were returned for 2025.",
    };
  }

  const period = "2025";
  if (currencies.length === 1) {
    const currency = currencies[0];
    const value = totals.get(currency) ?? 0;
    return {
      status: "ready",
      value,
      display: formatMoney(value, currency),
      period,
      unit: currency,
      detail: `Transaction expenditure · ${period} · original currency.`,
    };
  }

  const reporting =
    reportingCurrency?.status === "configured" && reportingCurrency.currency_code
      ? reportingCurrency.currency_code
      : null;
  if (reporting && expenditureQuery.conversion?.complete) {
    const converted = readNumericAggregation(expenditureQuery);
    if (converted !== null) {
      return {
        status: "ready",
        value: converted,
        display: formatMoney(converted, reporting),
        period,
        unit: reporting,
        detail: `Transaction expenditure · ${period} · reporting currency ${reporting}.`,
      };
    }
  }

  return {
    status: "multi_currency",
    currencies,
    period,
    detail: `Transaction expenditure in ${period} spans ${currencies.join(", ")}. Currencies are not combined without a configured reporting currency and FX path.`,
  };
}

export function buildBusinessDataMetric(
  datasets: DatasetSummary[] | null,
  error: string | null,
): KpiMetric {
  if (!datasets) {
    return {
      status: "unavailable",
      detail: error?.trim() || "Dataset inventory could not be loaded.",
    };
  }
  const recordCount = datasets.reduce((sum, dataset) => sum + dataset.row_count, 0);
  return {
    status: "ready",
    value: datasets.length,
    display: formatCount(datasets.length),
    unit: "datasets",
    detail: `${plural(recordCount, "record")} across current dataset versions.`,
  };
}

export function buildKnowledgeMetric(
  documents: KnowledgeDocument[] | null,
  error: string | null,
): KpiMetric {
  if (!documents) {
    return {
      status: "unavailable",
      detail: error?.trim() || "Knowledge documents could not be loaded.",
    };
  }
  const indexed = documents.filter((doc) => doc.status === "ready").length;
  const processing = documents.filter((doc) => doc.status === "processing").length;
  const failed = documents.filter((doc) => doc.status === "failed").length;
  const extra = [
    processing > 0 ? plural(processing, "processing") : null,
    failed > 0 ? plural(failed, "failed") : null,
  ]
    .filter(Boolean)
    .join(" · ");
  return {
    status: "ready",
    value: indexed,
    display: formatCount(indexed),
    unit: "documents",
    detail: extra
      ? `Indexed and available to the Assistant · ${extra}.`
      : "Indexed and available to the Assistant.",
  };
}

export function buildInsights(
  expenditureQuery: StructuredQueryResult | null,
  reportingCurrency: ReportingCurrency | null,
): BusinessInsight[] {
  return [buildQuarterlyExpenditureInsight(expenditureQuery, reportingCurrency)];
}

export function buildQuarterlyExpenditureInsight(
  expenditureQuery: StructuredQueryResult | null,
  reportingCurrency: ReportingCurrency | null,
): BusinessInsight {
  const title = "Expenditure by quarter";
  if (!expenditureQuery) {
    return {
      status: "unavailable",
      title,
      description: "Quarterly expenditure could not be loaded from the structured query API.",
    };
  }
  if (expenditureQuery.status !== "answered") {
    return {
      status: "unavailable",
      title,
      description: expenditureQuery.answer.trim() || "Quarterly expenditure is not available.",
    };
  }

  const byPeriod = new Map<string, Array<{ currency: string; amount: number }>>();
  for (const row of expenditureQuery.rows) {
    const period = asText(row.period);
    const currency = asText(row.currency_code);
    const amount = asFiniteNumber(row.total_amount);
    if (!period || !currency || amount === null) continue;
    const bucket = byPeriod.get(period) ?? [];
    bucket.push({ currency, amount });
    byPeriod.set(period, bucket);
  }

  const periods = [...byPeriod.keys()].sort();
  if (periods.length === 0) {
    return {
      status: "unavailable",
      title,
      description: "No quarterly expenditure rows were returned for 2025.",
    };
  }

  const rows: InsightRow[] = periods.map((period) => {
    const parts = (byPeriod.get(period) ?? [])
      .slice()
      .sort((left, right) => left.currency.localeCompare(right.currency))
      .map((item) => formatMoney(item.amount, item.currency));
    return {
      id: period,
      label: period,
      value: parts.join(" · "),
    };
  });

  const reportingConfigured =
    reportingCurrency?.status === "configured" && Boolean(reportingCurrency.currency_code);
  const currencyNote = reportingConfigured
    ? `Reporting currency ${reportingCurrency?.currency_code}. Original currency rows are shown when conversion is incomplete.`
    : "Original currencies only. Reporting currency is not configured, so amounts are not combined.";

  return {
    status: "ready",
    id: "expenditure-by-quarter-2025",
    title,
    description: "Transaction expenditure from expense transactions, grouped by quarter.",
    period: "2025",
    currencyNote,
    rows,
  };
}

export function buildKnowledgeSnapshot(
  documents: KnowledgeDocument[] | null,
  error: string | null,
): KnowledgeSnapshot {
  if (!documents) {
    return {
      status: "unavailable",
      title: "Knowledge unavailable",
      description: error?.trim() || "Indexed documents could not be loaded.",
    };
  }

  const indexed = documents.filter((doc) => doc.status === "ready");
  const typeCounts = new Map<string, number>();
  for (const doc of documents) {
    const label = documentTypeLabel(doc.content_type, doc.filename);
    typeCounts.set(label, (typeCounts.get(label) ?? 0) + 1);
  }
  const types = [...typeCounts.entries()]
    .map(([label, count]) => ({ label, count }))
    .sort((left, right) => right.count - left.count || left.label.localeCompare(right.label));

  const recent = [...documents]
    .filter((doc) => Boolean(doc.created_at))
    .sort((left, right) => right.created_at.localeCompare(left.created_at))
    .slice(0, 5)
    .map((doc) => ({
      id: doc.id,
      filename: doc.filename,
      status: doc.status,
      createdAt: doc.created_at || null,
    }));

  return {
    status: "ready",
    indexedCount: indexed.length,
    totalCount: documents.length,
    processingCount: documents.filter((doc) => doc.status === "processing").length,
    failedCount: documents.filter((doc) => doc.status === "failed").length,
    types,
    recent,
  };
}

export function buildConnectedData(
  datasets: DatasetSummary[] | null,
  error: string | null,
  relationshipCount: number | null,
): ConnectedDataState {
  if (!datasets) {
    return {
      status: "unavailable",
      title: "Connected data unavailable",
      description: error?.trim() || "Datasets could not be listed for this workspace.",
    };
  }
  if (datasets.length === 0) {
    return {
      status: "empty",
      title: "No datasets connected",
      description: "Upload CSV or Excel files in Data Explorer to populate this workspace.",
    };
  }

  const ranked = [...datasets].sort(
    (left, right) => right.row_count - left.row_count || left.name.localeCompare(right.name),
  );
  const recordCount = datasets.reduce((sum, dataset) => sum + dataset.row_count, 0);

  return {
    status: "ready",
    datasetCount: datasets.length,
    recordCount,
    relationshipCount,
    datasets: ranked.slice(0, 8).map((dataset) => ({
      id: dataset.id,
      name: dataset.name,
      label: formatDatasetLabel(dataset.name),
      status: dataset.status,
      rowCount: dataset.row_count,
      uploadedAt: dataset.uploaded_at || null,
    })),
  };
}

function currencyTotalsFromRows(
  rows: Record<string, unknown>[],
  amountKey: string,
): Map<string, number> {
  const totals = new Map<string, number>();
  for (const row of rows) {
    const currency = asText(row.currency_code);
    const amount = asFiniteNumber(row[amountKey]);
    if (!currency || amount === null) continue;
    totals.set(currency, (totals.get(currency) ?? 0) + amount);
  }
  return totals;
}

function readNumericAggregation(result: StructuredQueryResult): number | null {
  for (const aggregation of result.aggregations) {
    const value = asFiniteNumber(aggregation.value);
    if (value !== null) return value;
  }
  return null;
}

function readNumericRowField(result: StructuredQueryResult, keys: string[]): number | null {
  for (const row of result.rows) {
    for (const key of keys) {
      if (key in row) {
        const value = asFiniteNumber(row[key]);
        if (value !== null) return value;
      }
    }
    for (const value of Object.values(row)) {
      const numeric = asFiniteNumber(value);
      if (numeric !== null) return numeric;
    }
  }
  return null;
}

function asText(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function asFiniteNumber(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim()) {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}
