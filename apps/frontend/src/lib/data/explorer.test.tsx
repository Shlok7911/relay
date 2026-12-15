import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { DatasetList } from "@/components/data/dataset-library";
import { IssueList, RecordTable, SchemaTable } from "@/components/data/dataset-explorer";
import {
  datasetStatusLabel,
  formatRange,
  parseDatasetList,
  parseDatasetSummary,
  parseCurrencyMetadata,
  parseHeadcountSource,
  parseFxCoverage,
  parseReportingCurrency,
  parseSchema,
  type DatasetTable,
} from "@/lib/data/parse";
import { validateDatasetFile } from "@/lib/data/validate-file";
import { formatTimestamp } from "@/lib/overview/format";

const DATASET = {
  id: "11111111-1111-4111-8111-111111111111",
  name: "employees",
  status: "failed",
  filename: "employees.csv",
  file_type: "csv",
  file_size: 240,
  version_id: "22222222-2222-4222-8222-222222222222",
  version_number: 2,
  sheet_count: 1,
  row_count: 4,
  column_count: 2,
  error_count: 1,
  warning_count: 0,
  error_detail: "Validation found 1 blocking errors.",
  uploaded_at: "2026-12-13T12:00:00.000Z",
};

const TABLE: DatasetTable = {
  id: "33333333-3333-4333-8333-333333333333",
  name: "employees",
  position: 0,
  row_count: 4,
  column_count: 2,
  blank_row_count: 0,
  is_empty: false,
  suggested_domain: "employees",
  suggested_domain_label: "Employees",
  domain_confidence: 0.8,
  columns: [
    {
      id: "44444444-4444-4444-8444-444444444444",
      source_name: "employee_id",
      ordinal: 0,
      inferred_type: "string",
      semantic_role: "employee_id",
      semantic_label: "Employee ID",
      semantic_confidence: 0.92,
      semantic_origin: "system",
      validation_status: "inferred",
      null_count: 0,
      distinct_count: 3,
      duplicate_count: 1,
      sample_values: ["E-1001", "E-1002"],
      min_value: null,
      max_value: null,
      candidates: [],
    },
    {
      id: "55555555-5555-4555-8555-555555555555",
      source_name: "notes",
      ordinal: 1,
      inferred_type: "string",
      semantic_role: null,
      semantic_label: null,
      semantic_confidence: 0.58,
      semantic_origin: "unresolved",
      validation_status: "unresolved",
      null_count: 0,
      distinct_count: 2,
      duplicate_count: 0,
      sample_values: ["Joined in Dubai"],
      min_value: null,
      max_value: null,
      candidates: [{ role: "invoice_date", label: "Invoice date", confidence: 0.58 }],
    },
  ],
};

describe("data explorer", () => {
  it("accepts csv and xlsx uploads and rejects other files", () => {
    assert.equal(validateDatasetFile(file("employees.csv", 10)), null);
    assert.equal(validateDatasetFile(file("northstar.xlsx", 10)), null);
    assert.match(validateDatasetFile(file("policy.pdf", 10)) ?? "", /csv and .xlsx/);
    assert.match(validateDatasetFile(file("staff.csv.xlsx", 10)) ?? "", /more than one extension/);
    assert.match(validateDatasetFile(file("empty.csv", 0)) ?? "", /empty/);
  });

  it("reads a dataset summary without keeping a workspace id", () => {
    const parsed = parseDatasetSummary({ ...DATASET, workspace_id: "66666666-6666-4666-8666-666666666666" });
    assert.ok(parsed);
    assert.equal("workspace_id" in parsed, false);
    assert.equal(parseDatasetList({ datasets: [DATASET] })?.[0]?.filename, "employees.csv");
    assert.equal(parseDatasetSummary({ ...DATASET, filename: "" }), null);
    assert.equal(datasetStatusLabel("profiling"), "Profiling");
    assert.equal(formatRange("2021-03-14", "2022-01-08"), "2021-03-14 – 2022-01-08");
  });

  it("shows dataset status, schema meanings, issues, and source rows", () => {
    const list = renderToStaticMarkup(<DatasetList datasets={[DATASET]} />);
    assert.match(list, /employees/);
    assert.match(list, /Failed/);
    assert.match(list, /Validation found 1 blocking errors/);
    assert.match(list, new RegExp(formatTimestamp(DATASET.uploaded_at)));
    assert.doesNotMatch(list, /No datasets yet/);

    const schema = parseSchema({
      dataset_id: DATASET.id,
      version_id: DATASET.version_id,
      roles: [{ name: "employee_id", label: "Employee ID" }],
      tables: [TABLE],
    });
    assert.ok(schema);
    const table = renderToStaticMarkup(<SchemaTable table={schema.tables[0]} roles={schema.roles} />);
    assert.match(table, /Employee ID/);
    assert.match(table, /Unassigned/);
    assert.match(table, /Possible Invoice date/);
    assert.match(table, /92%/);

    const issues = renderToStaticMarkup(
      <IssueList
        issues={[
          {
            id: "77777777-7777-4777-8777-777777777777",
            severity: "error",
            code: "invalid_date",
            message: "Hire date “not-a-date” is not a valid date.",
            table_id: TABLE.id,
            table_name: "employees",
            column_id: TABLE.columns[0].id,
            column_name: "hire_date",
            row_index: 2,
            source_row: 4,
            source_value: "not-a-date",
          },
        ]}
      />,
    );
    assert.match(issues, /not-a-date/);
    assert.match(issues, /row 4/);

    const records = renderToStaticMarkup(
      <RecordTable
        preview={{
          dataset_id: DATASET.id,
          version_id: DATASET.version_id,
          table_id: TABLE.id,
          table_name: "employees",
          total: 4,
          limit: 50,
          offset: 0,
          columns: ["employee_id", "employee_name"],
          rows: [{ row_index: 0, source_row: 2, values: ["E-1001", "Amina Rahman"] }],
        }}
      />,
    );
    assert.match(records, /Amina Rahman/);
    assert.match(records, /1–1 of 4/);
  });
});

describe("workspace governance metadata", () => {
  it("parses headcount source and currency metadata", () => {
    assert.deepEqual(
      parseHeadcountSource({ status: "configured", dataset_id: DATASET.id, dataset_name: "employee_directory", reason: null }),
      { status: "configured", dataset_id: DATASET.id, dataset_name: "employee_directory", reason: null },
    );
    assert.equal(parseHeadcountSource({ status: "configured", dataset_id: "nope", dataset_name: null, reason: null }), null);
    const currency = parseCurrencyMetadata({
      status: "not_recorded", currency_code: null, provenance_type: null, source_reference: null,
      supplied_by: null, dataset_id: DATASET.id, version_id: DATASET.version_id, updated_at: null,
    });
    assert.equal(currency?.status, "not_recorded");
    assert.equal(currency?.currency_code, null);
    assert.deepEqual(parseReportingCurrency({ status: "configured", currency_code: "USD" }), {
      status: "configured",
      currency_code: "USD",
    });
    assert.equal(parseReportingCurrency({ status: "configured", currency_code: 1 }), null);
    const coverage = parseFxCoverage({
      preferred_provider: "frankfurter",
      allow_fallback: false,
      policy_origin: "system",
      default_valuation_purpose: "management_reporting",
      allowed_rate_types: ["reference", "official_buy"],
      allowed_valuation_purposes: ["informational", "management_reporting", "financial_reporting"],
      allow_triangulation: false,
      triangulation_status: "prohibited",
      triangulation_requirements: ["Both providers must stay visible."],
      allow_indicative: true,
      accounting_configured: false,
      settlement_configured: false,
      providers: [
        {
          name: "qcb",
          rate_type: "official_buy",
          rate_types: ["official_buy"],
          latest_observation: "2026-12-14",
          last_success_at: null,
          last_finished_at: null,
          last_status: null,
          last_error: null,
          currencies: ["QAR", "USD"],
          missing_pairs: ["USD/QAR"],
          unsupported_currencies: [],
        },
      ],
    });
    assert.equal(coverage?.accounting_configured, false);
    assert.equal(coverage?.triangulation_status, "prohibited");
    assert.equal(coverage?.providers[0]?.rate_type, "official_buy");
    assert.equal(parseFxCoverage({ preferred_provider: "frankfurter" }), null);
  });
});

function file(name: string, size: number): File {
  return new File([new Uint8Array(size)], name);
}
