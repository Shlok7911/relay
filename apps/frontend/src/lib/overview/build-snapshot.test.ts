import assert from "node:assert/strict";
import { describe, it } from "node:test";
import type { StructuredQueryResult } from "@/lib/assistant/structured";
import type { DatasetSummary, HeadcountSource } from "@/lib/data/parse";
import type { KnowledgeDocument } from "@/lib/knowledge/parse";
import {
  buildConnectedData,
  buildFinancialMetric,
  buildKnowledgeMetric,
  buildOverviewSnapshot,
  buildQuarterlyExpenditureInsight,
  buildWorkforceMetric,
  OVERVIEW_TAGLINE,
} from "./build-snapshot";

const WORKSPACE = {
  name: "Northstar Systems Group",
  id: "6b01b8ce-4ed0-4831-8199-881be1f1093a",
  slug: "northstar-systems-group",
};

function dataset(partial: Partial<DatasetSummary> & Pick<DatasetSummary, "id" | "name">): DatasetSummary {
  return {
    status: "ready",
    filename: `${partial.name}.csv`,
    file_type: "csv",
    file_size: 100,
    version_id: "11111111-1111-4111-8111-111111111111",
    version_number: 1,
    sheet_count: 1,
    row_count: 10,
    column_count: 3,
    error_count: 0,
    warning_count: 0,
    error_detail: null,
    uploaded_at: "2026-12-13T20:00:00.000Z",
    ...partial,
  };
}

function document(
  partial: Partial<KnowledgeDocument> & Pick<KnowledgeDocument, "id" | "filename">,
): KnowledgeDocument {
  return {
    content_type: "text/markdown",
    file_size: 100,
    status: "ready",
    error_detail: null,
    chunk_count: 4,
    created_at: "2026-12-13T20:00:00.000Z",
    updated_at: "2026-12-13T20:00:00.000Z",
    ...partial,
  };
}

function answeredQuery(rows: Record<string, unknown>[]): StructuredQueryResult {
  return {
    status: "answered",
    question: "q",
    interpreted_intent: "intent",
    answer: "ok",
    clarification_question: null,
    clarification_options: [],
    datasets_used: [],
    columns_used: [],
    applied_filters: [],
    aggregations: [],
    columns: [],
    rows,
    row_count: rows.length,
    matched_record_count: rows.length,
    total_row_count: rows.length,
    warnings: [],
    exclusions: {
      invalid_numeric: 0,
      invalid_date: 0,
      invalid_boolean: 0,
      formula_cells: 0,
      null_or_empty: 0,
      missing_currency: 0,
      ambiguous_currency: 0,
      invalid_currency: 0,
      conflicting_currency: 0,
      missing_fx_rate: 0,
      total_excluded: 0,
    },
    dataset_statuses: [],
    execution: {
      duration_ms: 1,
      read_only: true,
      statement_timeout_ms: 1000,
      row_limit: 100,
      truncated: false,
      dataset_counts: {},
    },
    comparison: null,
    conversion: null,
    valuation: null,
  };
}

describe("buildOverviewSnapshot", () => {
  it("uses workspace metadata for the company header", () => {
    const snapshot = buildOverviewSnapshot({
      workspace: WORKSPACE,
      datasets: [],
      documents: [],
      headcount: { status: "unconfigured", dataset_id: null, dataset_name: null, reason: null },
      reportingCurrency: { status: "unconfigured", currency_code: null },
      relationshipCount: 0,
      expenditureQuery: null,
      employeeQuery: null,
    });
    assert.equal(snapshot.workspace.name, "Northstar Systems Group");
    assert.equal(snapshot.workspace.slug, "northstar-systems-group");
    assert.equal(snapshot.tagline, OVERVIEW_TAGLINE);
  });

  it("shows not configured workforce when headcount source is unset", () => {
    const metric = buildWorkforceMetric(
      { status: "unconfigured", dataset_id: null, dataset_name: null, reason: null },
      null,
    );
    assert.equal(metric.status, "not_configured");
  });

  it("does not invent a financial total across currencies", () => {
    const metric = buildFinancialMetric(
      answeredQuery([
        { period: "2025-Q1", currency_code: "USD", total_amount: 100 },
        { period: "2025-Q1", currency_code: "QAR", total_amount: 200 },
      ]),
      { status: "unconfigured", currency_code: null },
    );
    assert.equal(metric.status, "multi_currency");
    if (metric.status === "multi_currency") {
      assert.deepEqual(metric.currencies, ["QAR", "USD"]);
      assert.equal(metric.period, "2025");
    }
  });

  it("shows a single-currency financial total when only one currency is present", () => {
    const metric = buildFinancialMetric(
      answeredQuery([{ period: "2025-Q1", currency_code: "USD", total_amount: 1250.5 }]),
      { status: "unconfigured", currency_code: null },
    );
    assert.equal(metric.status, "ready");
    if (metric.status === "ready") {
      assert.equal(metric.value, 1250.5);
      assert.match(metric.display, /USD/);
    }
  });

  it("marks financial data unavailable when the query fails", () => {
    const metric = buildFinancialMetric(null, null);
    assert.equal(metric.status, "unavailable");
  });

  it("counts indexed knowledge documents separately from uploads", () => {
    const metric = buildKnowledgeMetric(
      [
        document({ id: "11111111-1111-4111-8111-111111111111", filename: "a.md", status: "ready" }),
        document({ id: "22222222-2222-4222-8222-222222222222", filename: "b.md", status: "processing" }),
        document({ id: "33333333-3333-4333-8333-333333333333", filename: "c.md", status: "failed" }),
      ],
      null,
    );
    assert.equal(metric.status, "ready");
    if (metric.status === "ready") {
      assert.equal(metric.value, 1);
      assert.match(metric.detail, /processing/);
      assert.match(metric.detail, /failed/);
    }
  });

  it("builds connected data with human-readable dataset labels", () => {
    const state = buildConnectedData(
      [
        dataset({
          id: "11111111-1111-4111-8111-111111111111",
          name: "purchase_orders",
          row_count: 120,
        }),
        dataset({
          id: "22222222-2222-4222-8222-222222222222",
          name: "vendor_master",
          row_count: 40,
        }),
      ],
      null,
      3,
    );
    assert.equal(state.status, "ready");
    if (state.status === "ready") {
      assert.equal(state.datasets[0].label, "Purchase Orders");
      assert.equal(state.relationshipCount, 3);
    }
  });

  it("handles missing timestamps without fabricating activity", () => {
    const snapshot = buildOverviewSnapshot({
      workspace: WORKSPACE,
      datasets: [
        dataset({
          id: "11111111-1111-4111-8111-111111111111",
          name: "expense_transactions",
          uploaded_at: "",
        }),
      ],
      documents: [
        document({
          id: "11111111-1111-4111-8111-111111111111",
          filename: "policy.md",
          created_at: "2026-12-13T20:00:00.000Z",
        }),
      ],
      headcount: { status: "unconfigured", dataset_id: null, dataset_name: null, reason: null },
      reportingCurrency: null,
      relationshipCount: null,
      expenditureQuery: null,
      employeeQuery: null,
    });
    assert.equal(snapshot.connectedData.status, "ready");
    if (snapshot.connectedData.status === "ready") {
      assert.equal(snapshot.connectedData.datasets[0].uploadedAt, null);
    }
    assert.equal(snapshot.knowledgeSnapshot.status, "ready");
  });

  it("keeps partial API failures from zeroing unrelated sections", () => {
    const snapshot = buildOverviewSnapshot({
      workspace: WORKSPACE,
      datasets: null,
      documents: [document({ id: "11111111-1111-4111-8111-111111111111", filename: "policy.md" })],
      headcount: null,
      reportingCurrency: null,
      relationshipCount: null,
      expenditureQuery: null,
      employeeQuery: null,
      datasetsError: "datasets down",
      documentsError: null,
    });
    assert.equal(snapshot.businessData.status, "unavailable");
    assert.equal(snapshot.knowledge.status, "ready");
    assert.equal(snapshot.workforce.status, "unavailable");
  });

  it("renders quarterly insight rows with explicit currencies", () => {
    const insight = buildQuarterlyExpenditureInsight(
      answeredQuery([
        { period: "2025-Q1", currency_code: "USD", total_amount: 10 },
        { period: "2025-Q1", currency_code: "QAR", total_amount: 20 },
        { period: "2025-Q2", currency_code: "USD", total_amount: 30 },
      ]),
      { status: "unconfigured", currency_code: null },
    );
    assert.equal(insight.status, "ready");
    if (insight.status === "ready") {
      assert.equal(insight.period, "2025");
      assert.match(insight.rows[0].value, /QAR/);
      assert.match(insight.rows[0].value, /USD/);
      assert.match(insight.currencyNote, /not configured/i);
    }
  });

  it("uses configured headcount responses for workforce totals", () => {
    const headcount: HeadcountSource = {
      status: "configured",
      dataset_id: "11111111-1111-4111-8111-111111111111",
      dataset_name: "employee_directory",
      reason: null,
    };
    const query = answeredQuery([{ employee_count: 170 }]);
    query.aggregations = [
      {
        alias: "count",
        label: "count",
        function: "count",
        table_id: "t",
        table_name: "employees",
        column_id: null,
        column_name: null,
        value: 170,
        currency: null,
        excluded_count: 0,
      },
    ];
    const metric = buildWorkforceMetric(headcount, query);
    assert.equal(metric.status, "ready");
    if (metric.status === "ready") {
      assert.equal(metric.value, 170);
      assert.match(metric.detail, /Employee Directory/);
    }
  });
});
