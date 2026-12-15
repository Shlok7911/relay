import Link from "next/link";
import { ComparisonNotice } from "@/components/assistant/comparison-notice";
import { ExpenditureWinnerCards, expenditureWinnerGroups } from "@/components/assistant/expenditure-winners";
import {
  displayedCellValue,
  formatMetricValue,
  visibleResultColumns,
  type ConversionProvenance,
  type StructuredQueryResult,
} from "@/lib/assistant/structured";

export function StructuredAnswer({
  result,
  onClarificationSelect,
}: {
  result: StructuredQueryResult;
  onClarificationSelect?: (option: string, originalQuestion: string) => void;
}) {
  if (result.status === "clarification_needed") {
    return (
      <section role="status" className="w-full max-w-full rounded-2xl border border-info-border bg-info-background px-4 py-4">
        <h2 className="text-h4 text-foreground">Clarification needed</h2>
        <p className="mt-2 whitespace-pre-wrap text-body text-foreground">
          {result.clarification_question ?? result.answer}
        </p>
        {result.clarification_options.length > 0 ? (
          <div className="mt-3 flex flex-wrap gap-2">
            {result.clarification_options.map((option) => (
              <button
                key={option}
                type="button"
                onClick={() => onClarificationSelect?.(option, result.question)}
                className="rounded-lg border border-border bg-card px-3 py-1.5 text-body-sm text-foreground hover:bg-surface-secondary"
              >
                {option}
              </button>
            ))}
          </div>
        ) : null}
        <DatasetSources result={result} />
        <CalculationDetails result={result} />
      </section>
    );
  }

  if (result.status === "no_data" || result.status === "unsupported") {
    const unavailable = result.dataset_statuses.filter((item) => item.availability !== "queryable");
    return (
      <section role="status" className="w-full max-w-full rounded-2xl border border-info-border bg-info-background px-4 py-4">
        <h2 className="text-h4 text-foreground">
          {result.status === "no_data" ? "No queryable datasets" : "Unable to answer from current datasets"}
        </h2>
        <p className="mt-2 whitespace-pre-wrap text-body text-foreground">{result.answer}</p>
        {result.valuation && !result.valuation.suitable ? (
          <p className="mt-2 text-body-sm text-foreground">
            Valuation check: {purposeLabel(result.valuation.purpose)}. This result is not suitable for that use.
          </p>
        ) : null}
        {unavailable.length > 0 ? (
          <ul className="mt-3 flex flex-col gap-1.5">
            {unavailable.map((item) => (
              <li key={item.dataset_id} className="text-body-sm text-muted-foreground">
                <Link href={`/data/${item.dataset_id}`} className="text-link no-underline hover:underline">
                  {item.dataset_name}
                </Link>
                {" — "}
                {item.reason}
              </li>
            ))}
          </ul>
        ) : null}
        <div className="mt-3">
          <Link href="/data" className="text-body-sm text-link no-underline hover:underline">
            Open Data Explorer
          </Link>
        </div>
      </section>
    );
  }

  const scalarMetrics = result.aggregations.filter((agg) => agg.value !== null && agg.value !== undefined);
  const columns = visibleResultColumns(result.columns, result.comparison);
  const winnerGroups = expenditureWinnerGroups(columns, result.rows);
  const showTable = winnerGroups === null && columns.length > 0 && result.rows.length > 0;

  return (
    <article className="w-full max-w-full">
      <p className="mb-2 text-caption text-muted-foreground">
        Structured query · {result.matched_record_count.toLocaleString("en-US")}{" "}
        {result.matched_record_count === 1 ? "matching record" : "matching records"}
        {result.datasets_used.length > 0
          ? ` from ${result.datasets_used.map((ds) => `${ds.dataset_name} v${ds.version_number}`).join(", ")}`
          : ""}
      </p>

      <p className="whitespace-pre-wrap text-body text-foreground">{result.answer}</p>
      <ComparisonNotice comparison={result.comparison} />
      <ConversionNotice conversion={result.conversion} />

      {winnerGroups ? <ExpenditureWinnerCards groups={winnerGroups} /> : null}

      {scalarMetrics.length > 0 ? (
        <dl className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3">
          {scalarMetrics.map((metric) => (
            <div
              key={metric.alias}
              className="rounded-lg border border-border bg-surface-secondary px-3 py-2.5"
            >
              <dt className="text-caption text-muted-foreground">{metric.label}</dt>
              <dd className="mt-1 text-h4 font-semibold text-foreground">
                {formatMetricValue(metric.value, metric.currency)}
              </dd>
            </div>
          ))}
        </dl>
      ) : null}

      {showTable ? (
        <div className="mt-4 overflow-x-auto rounded-lg border border-border">
          <table className="w-full border-collapse text-left text-body-sm">
            <thead>
              <tr className="border-b border-border bg-surface-secondary">
                {columns.map((column) => (
                  <th
                    key={column.key}
                    scope="col"
                    className="whitespace-nowrap px-3 py-2 text-caption font-medium text-muted-foreground"
                  >
                    {column.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {result.rows.map((row, rowIndex) => (
                <tr key={rowIndex} className="border-b border-border last:border-b-0">
                  {columns.map((column) => (
                    <td key={column.key} className="whitespace-nowrap px-3 py-2 text-foreground">
                      {displayedCellValue(column.key, row[column.key], column.data_type, result.applied_filters)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          <div className="border-t border-border bg-surface-secondary px-3 py-1.5 text-caption text-muted-foreground">
            Showing {result.row_count.toLocaleString("en-US")}
            {result.total_row_count !== null && result.total_row_count > result.row_count
              ? ` of ${result.total_row_count.toLocaleString("en-US")}`
              : ""}{" "}
            {result.row_count === 1 ? "row" : "rows"}
            {result.execution.truncated ? " (truncated to query limit)" : ""}
          </div>
        </div>
      ) : null}

      {result.warnings.length > 0 || result.exclusions.total_excluded > 0 ? (
        <section
          role="status"
          className="mt-4 rounded-lg border border-warning-border bg-warning-subtle px-3 py-3"
        >
          <h3 className="text-label text-muted-foreground uppercase">Warnings & exclusions</h3>
          {result.exclusions.total_excluded > 0 ? (
            <p className="mt-1 text-body-sm text-foreground">
              {result.exclusions.total_excluded.toLocaleString("en-US")} invalid or un-evaluated cell value(s)
              excluded (numeric: {result.exclusions.invalid_numeric}, dates: {result.exclusions.invalid_date},
              formulas: {result.exclusions.formula_cells}).
            </p>
          ) : null}
          {result.warnings.length > 0 ? (
            <ul className="mt-1.5 flex flex-col gap-1">
              {result.warnings.map((warning) => (
                <li key={warning} className="text-body-sm text-foreground">
                  {warning}
                </li>
              ))}
            </ul>
          ) : null}
        </section>
      ) : null}

      <DatasetSources result={result} />
      <CalculationDetails result={result} />
    </article>
  );
}

function purposeLabel(purpose: string): string {
  switch (purpose) {
    case "informational":
      return "Informational conversion";
    case "management_reporting":
      return "Management reporting";
    case "financial_reporting":
      return "Financial reporting, not an accounting valuation";
    case "accounting":
      return "Accounting valuation";
    case "settlement":
      return "Settlement amount";
    default:
      return purpose;
  }
}

function ConversionNotice({ conversion }: { conversion: ConversionProvenance | null }) {
  if (!conversion) return null;
  return (
    <section className="mt-4 rounded-lg border border-border bg-surface-secondary px-3 py-3">
      <h3 className="text-label text-muted-foreground uppercase">FX conversion</h3>
      <p className="mt-1 text-body-sm text-foreground">
        {conversion.complete
          ? `Complete converted total in ${conversion.target_currency}. All ${conversion.source_row_count} source rows were converted.`
          : `Partial converted total in ${conversion.target_currency}. ${conversion.converted_row_count} of ${conversion.source_row_count} source rows were converted. ${conversion.excluded_row_count} were excluded. This is not the complete expenditure total.`}
      </p>
      <p className="mt-1 text-body-sm text-foreground">
        {conversion.valuation_purpose ? `${purposeLabel(conversion.valuation_purpose)} · ` : ""}
        {conversion.mode === "current" ? "Indicative current rate" : "Historical rates"} ·{" "}
        {conversion.providers.length > 0 ? conversion.providers.join(", ") : conversion.provider} · {conversion.rate_type}{" "}
        · {conversion.derived ? "derived inside one provider" : "direct observation"} ·{" "}
        {conversion.indicative ? "indicative, not a settlement quote" : "not a settlement or accounting rate"} · reporting{" "}
        {conversion.target_currency}
        {conversion.used_workspace_default ? " (workspace default)" : ""} · rounded {conversion.rounding_policy}
        {conversion.date_basis ? ` · date basis ${conversion.date_basis}` : ""}
        {conversion.observation_start
          ? ` · observations ${conversion.observation_start}${
              conversion.observation_end && conversion.observation_end !== conversion.observation_start
                ? ` to ${conversion.observation_end}`
                : ""
            }`
          : ""}
        {conversion.fallback_used ? " · configured provider fallback" : ""}
      </p>
      {conversion.original_breakdown.length > 0 ? (
        <table className="mt-2 w-full border-collapse text-left text-body-sm">
          <thead>
            <tr className="border-b border-border">
              <th className="py-1 text-caption text-muted-foreground">Original currency</th>
              <th className="py-1 text-caption text-muted-foreground">Original amount</th>
              <th className="py-1 text-caption text-muted-foreground">Converted</th>
            </tr>
          </thead>
          <tbody>
            {conversion.original_breakdown.map((row) => (
              <tr key={row.currency} className="border-b border-border last:border-b-0">
                <td className="py-1">{row.currency}</td>
                <td className="py-1">{row.original_amount}</td>
                <td className="py-1">{row.excluded ? "Excluded" : (row.converted_amount ?? "—")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {conversion.missing_rate_currencies.length > 0 ? (
        <p className="mt-2 text-body-sm text-foreground">
          Excluded currencies: {conversion.missing_rate_currencies.join(", ")}. Those source amounts were not converted
          and were not treated as zero.
        </p>
      ) : null}
    </section>
  );
}

function DatasetSources({ result }: { result: StructuredQueryResult }) {
  if (result.datasets_used.length === 0) return null;
  return (
    <div className="mt-4 border-t border-border pt-3">
      <h3 className="text-label text-muted-foreground uppercase">Datasets used</h3>
      <ul className="mt-2 flex flex-wrap gap-2">
        {result.datasets_used.map((source) => (
          <li key={`${source.dataset_id}-${source.table_id}`}>
            <Link
              href={`/data/${source.dataset_id}`}
              className="inline-flex items-center rounded-lg border border-border bg-surface-secondary px-2.5 py-1 text-caption text-link no-underline hover:underline"
            >
              {source.dataset_name} · {source.table_name} (v{source.version_number})
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

function CalculationDetails({ result }: { result: StructuredQueryResult }) {
  const hasDetails =
    Boolean(result.interpreted_intent) ||
    result.applied_filters.length > 0 ||
    result.columns_used.length > 0;
  if (!hasDetails) return null;

  return (
    <details className="mt-4 rounded-lg border border-border bg-surface-secondary px-3 py-2">
      <summary className="cursor-pointer text-body-sm text-foreground">How this was calculated</summary>
      <div className="mt-2 flex flex-col gap-2 text-body-sm text-foreground">
        {result.interpreted_intent ? (
          <p>
            <span className="text-muted-foreground">Intent: </span>
            {result.interpreted_intent}
          </p>
        ) : null}
        {result.applied_filters.length > 0 ? (
          <div>
            <p className="text-caption text-muted-foreground uppercase">Applied filters</p>
            <ul className="mt-1 flex flex-col gap-0.5">
              {result.applied_filters.map((filter) => (
                <li key={filter}>{filter}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {result.columns_used.length > 0 ? (
          <div>
            <p className="text-caption text-muted-foreground uppercase">Columns referenced</p>
            <ul className="mt-1 flex flex-wrap gap-1.5">
              {result.columns_used.map((col) => (
                <li
                  key={`${col.table_id}-${col.column_id}`}
                  className="rounded border border-border bg-card px-2 py-0.5 text-caption"
                >
                  {col.table_name}.{col.source_name}
                  {col.semantic_role ? ` (${col.semantic_role})` : ` (${col.inferred_type})`}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        <p className="text-caption text-muted-foreground">
          Read-only query executed in {Math.round(result.execution.duration_ms)} ms · matched{" "}
          {result.matched_record_count.toLocaleString("en-US")} record(s) · excluded{" "}
          {result.exclusions.total_excluded.toLocaleString("en-US")} invalid/formula cell(s) ·{" "}
          {result.exclusions.null_or_empty.toLocaleString("en-US")} empty cell(s).
        </p>
      </div>
    </details>
  );
}
