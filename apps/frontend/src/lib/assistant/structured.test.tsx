import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { AssistantTranscript } from "@/components/assistant/assistant-transcript";
import {
  displayedCellValue,
  formatCellValue,
  formatMetricValue,
  parseStructuredQueryResponse,
} from "@/lib/assistant/structured";

const DATASET_ID = "11111111-1111-4111-8111-111111111111";
const VERSION_ID = "22222222-2222-4222-8222-222222222222";
const TABLE_ID = "33333333-3333-4333-8333-333333333333";
const COL_DEPT = "44444444-4444-4444-8444-444444444444";
const COL_AMT = "55555555-5555-4555-8555-555555555555";

describe("structured business query rendering", () => {
  it("parses and renders metrics, result table, warnings, exclusions, dataset links, and calculation details", () => {
    const parsed = parseStructuredQueryResponse({
      status: "answered",
      question: "What was total QAR expenditure by department in Q4 2025?",
      interpreted_intent: "Sum QAR expenditure by department in Q4 2025",
      answer: "Engineering spent QAR 2,000 and Finance spent QAR 500 across 3 matching records.",
      datasets_used: [
        {
          dataset_id: DATASET_ID,
          dataset_name: "Expenses",
          version_id: VERSION_ID,
          version_number: 2,
          table_id: TABLE_ID,
          table_name: "Q4 Expenses",
          filename: "expenses_v2.csv",
        },
      ],
      columns_used: [
        {
          table_id: TABLE_ID,
          table_name: "Q4 Expenses",
          column_id: COL_DEPT,
          source_name: "department",
          semantic_role: "department",
          inferred_type: "string",
          validation_status: "inferred",
        },
        {
          table_id: TABLE_ID,
          table_name: "Q4 Expenses",
          column_id: COL_AMT,
          source_name: "amount",
          semantic_role: "amount",
          inferred_type: "decimal",
          validation_status: "confirmed",
        },
      ],
      applied_filters: ["Q4 Expenses.currency = QAR"],
      aggregations: [
        {
          alias: "total_qar",
          label: "SUM(amount)",
          function: "sum",
          table_id: TABLE_ID,
          table_name: "Q4 Expenses",
          column_id: COL_AMT,
          column_name: "amount",
          value: 2500,
          currency: "QAR",
          excluded_count: 1,
        },
      ],
      columns: [
        { key: "department", label: "department", data_type: "string", semantic_role: "department", is_aggregation: false },
        { key: "total_qar", label: "SUM(amount)", data_type: "decimal", semantic_role: "amount", is_aggregation: true },
      ],
      rows: [
        { department: "Engineering", total_qar: 2000 },
        { department: "Finance", total_qar: 500 },
      ],
      row_count: 2,
      matched_record_count: 3,
      total_row_count: 2,
      warnings: ["Excluded 1 row(s) with invalid numeric values in 'Q4 Expenses.amount'."],
      exclusions: {
        invalid_numeric: 1,
        invalid_date: 0,
        invalid_boolean: 0,
        formula_cells: 0,
        null_or_empty: 0,
        missing_currency: 0,
        ambiguous_currency: 0,
        invalid_currency: 0,
        conflicting_currency: 0,
        total_excluded: 1,
      },
      dataset_statuses: [],
      execution: {
        duration_ms: 14.3,
        read_only: true,
        statement_timeout_ms: 5000,
        row_limit: 50,
        truncated: false,
        dataset_counts: { queryable: 1, failed: 0, processing: 0, empty: 0 },
      },
    });

    assert.ok(parsed);
    const html = renderToStaticMarkup(
      <AssistantTranscript messages={[{ id: "m1", role: "structured", result: parsed }]} />,
    );
    assert.match(html, /Engineering spent QAR 2,000/);
    assert.match(html, /QAR 2,500/);
    assert.match(html, /Engineering/);
    assert.match(html, /2,000/);
    assert.match(html, /Warnings &amp; exclusions/);
    assert.match(html, /Excluded 1 row\(s\) with invalid numeric values/);
    assert.match(html, new RegExp(`/data/${DATASET_ID}`));
    assert.match(html, /Expenses · Q4 Expenses \(v2\)/);
    assert.match(html, /How this was calculated/);
    assert.match(html, /Q4 Expenses\.currency = QAR/);
    assert.match(html, /Read-only query executed in 14 ms/);
  });

  it("renders clarification prompts with clickable option labels", () => {
    const parsed = parseStructuredQueryResponse({
      status: "clarification_needed",
      question: "What was total spend?",
      answer: "Matching rows contain multiple currencies (EUR, QAR). Specify a currency.",
      clarification_question: "Which currency should be used?",
      clarification_options: ["Filter to QAR", "Filter to EUR", "Group results by currency"],
      execution: { duration_ms: 5, read_only: true, statement_timeout_ms: 5000, row_limit: 50, truncated: false },
    });
    assert.ok(parsed);
    const html = renderToStaticMarkup(
      <AssistantTranscript messages={[{ id: "m2", role: "structured", result: parsed }]} />,
    );
    assert.match(html, /Clarification needed/);
    assert.match(html, /Which currency should be used\?/);
    assert.match(html, /Filter to QAR/);
    assert.match(html, /Group results by currency/);
  });

  it("renders failed dataset statuses without pretending data exists", () => {
    const parsed = parseStructuredQueryResponse({
      status: "no_data",
      question: "How many invoices?",
      answer: "No queryable structured datasets are currently available.",
      dataset_statuses: [
        {
          dataset_id: DATASET_ID,
          dataset_name: "Invoices",
          availability: "failed",
          version_id: VERSION_ID,
          version_number: 2,
          filename: "invoices_v2.csv",
          status: "failed",
          error_detail: "Validation found 1 blocking error.",
          error_count: 1,
          warning_count: 0,
          reason: "Dataset 'Invoices' version 2 failed validation and is excluded. Relay does not silently fall back to an earlier version.",
        },
      ],
      execution: { duration_ms: 2, read_only: true, statement_timeout_ms: 5000, row_limit: 0, truncated: false },
    });
    assert.ok(parsed);
    const html = renderToStaticMarkup(
      <AssistantTranscript messages={[{ id: "m3", role: "structured", result: parsed }]} />,
    );
    assert.match(html, /No queryable datasets/);
    assert.match(html, /does not silently fall back/);
    assert.match(html, /Open Data Explorer/);
  });

  it("formats metric and cell values cleanly", () => {
    assert.equal(formatMetricValue(1250.5, "QAR"), "QAR 1,250.50");
    assert.equal(formatMetricValue(null, "QAR"), "—");
    assert.equal(formatCellValue(true, "boolean"), "Yes");
    assert.equal(formatCellValue(42, "integer"), "42");
    assert.equal(
      displayedCellValue("period", "", "string", ["expense_transactions.transaction_date between 2025-01-01 and 2025-12-31"]),
      "2025",
    );
    assert.equal(displayedCellValue("period", "2025-Q3", "string", ["2025"]), "2025-Q3");
    assert.equal(
      displayedCellValue("period", "", "string", ["between 2024-01-01 and 2025-12-31"]),
      "—",
    );
  });
});
