import Link from "next/link";
import {
  citationLabel,
  isSubstantiveExcerpt,
  unansweredSuggestions,
  visibleLimitations,
  type Citation,
} from "@/lib/assistant/answer";
import { CitedProse } from "@/components/assistant/cited-prose";
import {
  conflictLabel,
  statusHeading,
  type AnswerStatus,
  type EvidenceConflict,
  type UnifiedAssistantResponse,
} from "@/lib/assistant/query";
import { ComparisonNotice } from "@/components/assistant/comparison-notice";
import { ExpenditureWinnerCards, expenditureWinnerGroups } from "@/components/assistant/expenditure-winners";
import {
  displayedCellValue,
  formatMetricValue,
  visibleResultColumns,
  type StructuredEvidence,
} from "@/lib/assistant/structured";

export function UnifiedAnswer({
  result,
  onClarificationSelect,
  onRetry,
  onCitationSelect,
  priorUserQuestions = [],
}: {
  result: UnifiedAssistantResponse;
  onClarificationSelect?: (option: string) => void;
  onRetry?: () => void;
  onCitationSelect?: (citation: Citation) => void;
  priorUserQuestions?: string[];
}) {
  if (result.status === "clarification_needed") {
    return (
      <section role="status" className="w-full max-w-full rounded-2xl border border-info-border bg-info-background px-4 py-4">
        <StatusBadge status={result.status} route={result.route} />
        <h2 className="mt-2 text-h4 text-foreground">{statusHeading(result.status)}</h2>
        <p className="mt-2 whitespace-pre-wrap text-body text-foreground">
          {result.clarification_question ?? result.answer}
        </p>
        <ClarificationChips options={result.clarification_options} onSelect={onClarificationSelect} />
        <SupportingEvidence result={result} />
      </section>
    );
  }

  if (result.status === "provider_error") {
    return (
      <section role="alert" className="w-full max-w-full rounded-2xl border border-danger-border bg-danger-subtle px-4 py-4">
        <StatusBadge status={result.status} route={result.route} />
        <h2 className="mt-2 text-h4 text-foreground">{statusHeading(result.status)}</h2>
        <p className="mt-2 whitespace-pre-wrap text-body text-foreground">{userSafeAnswer(result)}</p>
        {onRetry ? (
          <button
            type="button"
            onClick={onRetry}
            className="mt-3 rounded-lg border border-border bg-card px-3 py-1.5 text-body-sm text-foreground hover:bg-surface-secondary"
          >
            Retry
          </button>
        ) : null}
      </section>
    );
  }

  const isInfoTone = result.status !== "answered" && result.status !== "partial";
  const followUps = unansweredSuggestions(result.suggested_questions ?? [], priorUserQuestions);
  const gapNoted =
    visibleLimitations(result.limitations).length > 0 || visibleLimitations(result.missing_evidence).length > 0;

  return (
    <article
      className={
        isInfoTone
          ? "w-full max-w-full rounded-2xl border border-info-border bg-info-background px-4 py-4"
          : "w-full max-w-full"
      }
    >
      <StatusBadge status={result.status} route={result.route} explained={gapNoted} />
      {result.status !== "answered" && result.status !== "partial" ? (
        <h2 className="mt-2 text-h4 text-foreground">{statusHeading(result.status)}</h2>
      ) : null}
      <AnswerBody result={result} onCitationSelect={onCitationSelect} />
      <FailedSourceNotes result={result} />
      <KpiCards evidence={result.structured_evidence} />
      <ResultsTable evidence={result.structured_evidence} />
      <LimitationNote items={visibleLimitations(result.limitations)} />
      <LimitationNote items={visibleLimitations(result.missing_evidence)} />
      <Conflicts conflicts={result.conflicts} />
      <SuggestedQuestions questions={followUps} onSelect={onClarificationSelect} />
      {result.inferences.length > 0 ? (
        <details className="mt-4 border-t border-border pt-3">
          <summary className="cursor-pointer text-label text-muted-foreground uppercase">Inference</summary>
          <ul className="mt-2 flex flex-col gap-1">
            {result.inferences.map((item) => (
              <li key={item} className="text-body-sm text-foreground">
                {item}
              </li>
            ))}
          </ul>
          <p className="mt-1 text-caption text-muted-foreground">These points go beyond a direct quotation.</p>
        </details>
      ) : null}
      {result.warnings.length > 0 || (result.structured_evidence?.exclusions.total_excluded ?? 0) > 0 ? (
        <details className="mt-4">
          <summary className="cursor-pointer text-label text-muted-foreground uppercase">Warnings</summary>
          <section role="status" className="mt-2 rounded-lg border border-warning-border bg-warning-subtle px-3 py-3">
            {(result.structured_evidence?.exclusions.total_excluded ?? 0) > 0 ? (
              <p className="text-body-sm text-foreground">
                {result.structured_evidence!.exclusions.total_excluded.toLocaleString("en-US")} invalid or unevaluated
                value(s) were excluded from the structured result.
              </p>
            ) : null}
            <ul className="mt-1.5 flex flex-col gap-1">
              {result.warnings.map((warning) => (
                <li key={warning} className="text-body-sm text-foreground">
                  {warning}
                </li>
              ))}
            </ul>
          </section>
        </details>
      ) : null}
      <SourcesAndEvidence result={result} onCitationSelect={onCitationSelect} />
      <SupportingEvidence result={result} />
    </article>
  );
}

function AnswerBody({
  result,
  onCitationSelect,
}: {
  result: UnifiedAssistantResponse;
  onCitationSelect?: (citation: Citation) => void;
}) {
  return (
    <CitedProse
      className="mt-2"
      answer={result.answer}
      citations={result.citations}
      onCitationSelect={onCitationSelect}
    />
  );
}

function LimitationNote({ items }: { items: string[] }) {
  if (items.length === 0) return null;
  return <p className="mt-3 text-body-sm text-muted-foreground">{items.join(" ")}</p>;
}

function StatusBadge({
  status,
  route,
  explained = false,
}: {
  status: AnswerStatus;
  route: UnifiedAssistantResponse["route"];
  explained?: boolean;
}) {
  const routeLabel =
    route === "hybrid"
      ? "Documents and business data"
      : route === "documents"
        ? "Documents"
        : route === "structured_data"
          ? "Business data"
          : "Assistant";
  return (
    <p className="text-caption text-muted-foreground">
      {routeLabel}
      {status === "partial" && explained ? " · part of this question is not covered" : ""}
    </p>
  );
}

function SuggestedQuestions({
  questions,
  onSelect,
}: {
  questions: string[];
  onSelect?: (option: string) => void;
}) {
  if (questions.length === 0) return null;
  return (
    <div className="mt-4">
      <h3 className="text-label text-muted-foreground uppercase">Continue</h3>
      <div className="mt-2 flex flex-wrap gap-2">
        {questions.map((question) => (
          <button
            key={question}
            type="button"
            onClick={() => onSelect?.(question)}
            className="rounded-lg border border-border bg-surface-secondary px-3 py-1.5 text-left text-body-sm text-foreground hover:bg-card"
          >
            {question}
          </button>
        ))}
      </div>
    </div>
  );
}

function ClarificationChips({
  options,
  onSelect,
}: {
  options: string[];
  onSelect?: (option: string) => void;
}) {
  if (options.length === 0) return null;
  return (
    <div className="mt-3 flex flex-wrap gap-2">
      {options.map((option) => (
        <button
          key={option}
          type="button"
          onClick={() => onSelect?.(option)}
          className="rounded-lg border border-border bg-card px-3 py-1.5 text-body-sm text-foreground hover:bg-surface-secondary"
        >
          {option}
        </button>
      ))}
    </div>
  );
}

function FailedSourceNotes({ result }: { result: UnifiedAssistantResponse }) {
  if (!result.document_error && !result.structured_error) return null;
  return (
    <ul className="mt-3 flex flex-col gap-1">
      {result.document_error ? (
        <li className="text-body-sm text-muted-foreground">Documents: {result.document_error.message}</li>
      ) : null}
      {result.structured_error ? (
        <li className="text-body-sm text-muted-foreground">Business data: {result.structured_error.message}</li>
      ) : null}
    </ul>
  );
}

function KpiCards({ evidence }: { evidence: StructuredEvidence | null }) {
  if (!evidence) return null;
  const metrics = evidence.aggregations.filter((item) => item.value !== null && item.value !== undefined);
  if (metrics.length === 0) return null;
  return (
    <dl className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3">
      {metrics.map((metric) => (
        <div key={metric.alias} className="rounded-lg border border-border bg-surface-secondary px-3 py-2.5">
          <dt className="text-caption text-muted-foreground">{metric.label}</dt>
          <dd className="mt-1 text-h4 font-semibold text-foreground">
            {formatMetricValue(metric.value, metric.currency)}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function ResultsTable({ evidence }: { evidence: StructuredEvidence | null }) {
  if (!evidence || evidence.result_columns.length === 0 || evidence.rows.length === 0) {
    return <ComparisonNotice comparison={evidence?.comparison ?? null} />;
  }
  if (evidence.rows.length === 1 && evidence.aggregations.some((item) => item.value !== null && item.value !== undefined)) {
    return <ComparisonNotice comparison={evidence.comparison} />;
  }
  const columns = visibleResultColumns(evidence.result_columns, evidence.comparison);
  const winnerGroups = expenditureWinnerGroups(columns, evidence.rows);
  if (winnerGroups) return <ExpenditureWinnerCards groups={winnerGroups} />;
  return (
    <>
      <ComparisonNotice comparison={evidence.comparison} />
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
            {evidence.rows.map((row, rowIndex) => (
              <tr key={rowIndex} className="border-b border-border last:border-b-0">
                {columns.map((column) => (
                  <td key={column.key} className="whitespace-nowrap px-3 py-2 text-foreground">
                    {displayedCellValue(column.key, row[column.key], column.data_type, evidence.applied_filters)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        <div className="border-t border-border bg-surface-secondary px-3 py-1.5 text-caption text-muted-foreground">
          Showing {evidence.row_count.toLocaleString("en-US")}
          {evidence.total_row_count !== null && evidence.total_row_count > evidence.row_count
            ? ` of ${evidence.total_row_count.toLocaleString("en-US")}`
            : ""}{" "}
          {evidence.row_count === 1 ? "row" : "rows"}
        </div>
      </div>
    </>
  );
}

function Conflicts({ conflicts }: { conflicts: EvidenceConflict[] }) {
  if (conflicts.length === 0) return null;
  return (
    <section className="mt-4 rounded-lg border border-warning-border bg-warning-subtle px-3 py-3" role="status">
      <h3 className="text-label text-muted-foreground uppercase">How the sources relate</h3>
      <ul className="mt-2 flex flex-col gap-1">
        {conflicts.map((conflict) => (
          <li key={conflict.summary} className="text-body-sm text-foreground">
            <span className="font-medium">{conflictLabel(conflict.classification)}.</span> {conflict.summary}
          </li>
        ))}
      </ul>
    </section>
  );
}

function SourcesAndEvidence({
  result,
  onCitationSelect,
}: {
  result: UnifiedAssistantResponse;
  onCitationSelect?: (citation: Citation) => void;
}) {
  const citations = result.citations.filter(
    (citation) => citation.filename.trim() && isSubstantiveExcerpt(citation.excerpt),
  );
  const datasets = (result.structured_evidence?.sources ?? result.structured_sources).filter((source) =>
    source.dataset_name.trim(),
  );
  if (citations.length === 0 && datasets.length === 0) return null;
  return (
    <details className="mt-4 border-t border-border pt-3">
      <summary className="cursor-pointer text-label text-muted-foreground uppercase">Sources & Evidence</summary>
      <ul className="mt-2 flex flex-col gap-2">
        {datasets.map((source) => (
          <li key={`${source.dataset_id}-${source.table_id ?? "table"}`}>
            <div className="rounded-lg border border-border bg-surface-secondary px-3 py-2">
              <p className="text-body-sm text-foreground">
                <Link href={`/data/${source.dataset_id}`} className="text-link no-underline hover:underline">
                  {source.dataset_name}
                </Link>
                {source.version_number !== null ? ` · version ${source.version_number}` : ""}
                {source.table_name ? ` · ${source.table_name}` : ""}
              </p>
            </div>
          </li>
        ))}
        {citations.map((citation) => (
          <li key={citation.chunk_id}>
            <div className="rounded-lg border border-border bg-surface-secondary px-3 py-2">
              <button
                type="button"
                className="text-left text-body-sm text-link underline decoration-border-strong underline-offset-2 hover:decoration-link"
                data-document-id={citation.document_id}
                data-chunk-id={citation.chunk_id}
                onClick={() => onCitationSelect?.(citation)}
              >
                {citationLabel(citation)}
              </button>
              <p className="mt-2 whitespace-pre-wrap text-body-sm text-foreground">{citation.excerpt}</p>
            </div>
          </li>
        ))}
      </ul>
    </details>
  );
}

function SupportingEvidence({ result }: { result: UnifiedAssistantResponse }) {
  const evidence = result.structured_evidence;
  if (!evidence) return null;
  const sources = evidence.sources.filter((source) => source.dataset_name.trim());
  const calculations = evidence.aggregations.filter((item) => item.label.trim());
  const hasDetails =
    Boolean(evidence.interpreted_intent) ||
    evidence.applied_filters.length > 0 ||
    sources.length > 0 ||
    calculations.length > 0 ||
    evidence.columns_used.length > 0;
  if (!hasDetails) return null;
  return (
    <details className="mt-4 rounded-lg border border-border bg-surface-secondary px-3 py-2">
      <summary className="cursor-pointer text-body-sm text-foreground">How this was calculated</summary>
      <div className="mt-2 flex flex-col gap-2 text-body-sm text-foreground">
        {sources.map((source) => (
          <p key={`${source.dataset_id}-${source.table_id ?? "table"}`}>
            <Link href={`/data/${source.dataset_id}`} className="text-link no-underline hover:underline">
              {source.dataset_name}
            </Link>
            {source.version_number !== null ? ` · version ${source.version_number}` : ""}
            {source.table_name ? ` · ${source.table_name}` : ""}
          </p>
        ))}
        {calculations.map((item) => (
          <p key={item.alias}>
            <span className="text-muted-foreground">Calculation: </span>
            {item.label}
          </p>
        ))}
        {evidence.interpreted_intent ? (
          <p>
            <span className="text-muted-foreground">Intent: </span>
            {evidence.interpreted_intent}
          </p>
        ) : null}
        {evidence.applied_filters.length > 0 ? (
          <div>
            <p className="text-caption text-muted-foreground uppercase">Applied filters</p>
            <ul className="mt-1 flex flex-col gap-0.5">
              {evidence.applied_filters.map((filter) => (
                <li key={filter}>{filter}</li>
              ))}
            </ul>
          </div>
        ) : null}
        <p className="text-caption text-muted-foreground">
          Matched {evidence.matched_record_count.toLocaleString("en-US")} record(s) · excluded{" "}
          {evidence.excluded_record_count.toLocaleString("en-US")} value(s).
        </p>
      </div>
    </details>
  );
}

function userSafeAnswer(result: UnifiedAssistantResponse): string {
  return result.answer.replace(/https?:\/\/\S+/g, "").trim() || "The assistant could not complete this question.";
}
