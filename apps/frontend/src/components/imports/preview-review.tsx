"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { FileSearch } from "lucide-react";
import { ImportBreadcrumbs } from "@/components/imports/import-breadcrumbs";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import { CountCard, EntityCounts, SkippedSheets } from "@/components/imports/plan-figures";
import { PlanRecoveryNotice } from "@/components/imports/plan-recovery";
import { OverviewEmpty } from "@/components/overview/overview-empty";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { cn } from "@/lib/cn";
import { entityLabel } from "@/lib/imports/format";
import { generatePreview } from "@/lib/imports/plan-client";
import {
  actionLabel,
  blockingIssues,
  canContinueToCommit,
  canGeneratePreview,
  defaultPreviewQuery,
  fieldKindLabel,
  formatFieldValue,
  formatRawValue,
  issueExplanation,
  nextPreviewQuery,
  outcomeLabel,
  partitionIssues,
  planRecovery,
  previewPath,
  previousPreviewQuery,
  rowIssueKey,
  severityLabel,
  sheetOptions,
  transformedDiffers,
  warningIssues,
  type ImportIssue,
  type IssueList,
  type PlanResult,
  type PreviewField,
  type PreviewPage,
  type PreviewQuery,
  type PreviewRow,
} from "@/lib/imports/plan";
import type { ImportJob } from "@/lib/imports/types";
import { formatCount } from "@/lib/overview/format";
import type { RelayFailure } from "@/lib/api/errors";

const disabledClass = "disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground";

export function PreviewReview({
  job,
  query,
  preview,
  issues,
  sheetNames,
}: {
  job: ImportJob;
  query: PreviewQuery;
  preview: PlanResult<PreviewPage>;
  issues: PlanResult<IssueList>;
  sheetNames: string[];
}) {
  const router = useRouter();
  const lock = useRef({ held: false });
  const [generating, setGenerating] = useState(false);
  const [generated, setGenerated] = useState<PreviewPage | null>(null);
  const [generatedIssues, setGeneratedIssues] = useState<PlanResult<IssueList> | null>(null);
  const [actionError, setActionError] = useState<RelayFailure | null>(null);

  const page = generated ?? (preview.ok ? preview.data : null);
  const issueResult = generatedIssues ?? issues;
  const failure = actionError ?? (page ? null : preview.ok ? null : preview);
  const ready = canContinueToCommit(job.status, page);
  const locked = job.status === "committed" || job.status === "committing";

  async function onGenerate() {
    setActionError(null);
    setGenerating(true);
    const result = await generatePreview(job.id, lock.current);
    if (!result.ok && result.code === "duplicate_submit") return;
    if (!result.ok) {
      setGenerating(false);
      setActionError(result);
      return;
    }
    setGenerated(result.data);
    setGeneratedIssues(result.issues);
    setGenerating(false);
    router.replace(previewPath(job.id, defaultPreviewQuery()));
    router.refresh();
  }

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-col gap-3">
        <ImportBreadcrumbs job={job} current="Preview" />
        <div className="flex flex-col gap-2">
          <h2 className="text-h2 text-foreground">Review import</h2>
          <p className="max-w-3xl text-body text-muted-foreground">
            This is a read-only plan of the records Relay will insert. Existing identifiers are rejected and are not
            updated.
          </p>
        </div>
        <dl className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <dt className="text-caption text-muted-foreground">Mapping revision</dt>
            <dd className="mt-1 text-body text-foreground">{formatCount(page?.mapping_revision ?? job.mapping_revision)}</dd>
          </div>
          <div>
            <dt className="text-caption text-muted-foreground">Operational data</dt>
            <dd className="mt-1 text-body text-foreground">
              {locked ? "This job is no longer open for a new preview." : "No operational data has been written yet."}
            </dd>
          </div>
          <div>
            <dt className="text-caption text-muted-foreground">Ready to commit</dt>
            <dd className="mt-1 text-body text-foreground">{page ? (page.ready_to_commit ? "Yes" : "No") : "No preview"}</dd>
          </div>
        </dl>
      </header>

      {failure && !page ? (
        <PlanRecoveryNotice
          recovery={planRecovery(failure.code, job.id, failure.message)}
          extra={
            canGeneratePreview(job.status) && (failure.code === "preview_not_found" || planRecovery(failure.code, job.id, failure.message).offerGenerate) ? (
              <GenerateButton busy={generating} onGenerate={onGenerate} />
            ) : null
          }
        />
      ) : null}

      {actionError && page ? (
        <PlanRecoveryNotice recovery={planRecovery(actionError.code, job.id, actionError.message)} />
      ) : null}

      {page ? (
        <>
          <section aria-label="Preview summary" className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <CountCard label="Records to insert" value={page.insert_count} detail="New records only. Existing identifiers are rejected." />
            <CountCard label="Rejected records" value={page.reject_count} detail="Rejected rows are not inserted." />
            <CountCard label="Blocking errors" value={page.blocking_count} detail="Blocking errors prevent commit." />
            <CountCard label="Warnings" value={page.warning_count} detail="Warnings do not prevent commit." />
          </section>

          <p className="max-w-3xl text-body-sm text-muted-foreground">
            Update count {formatCount(page.update_count)}. Unchanged count {formatCount(page.unchanged_count)}. Both are
            expected to be zero. This import does not update existing records. Allow partial is{" "}
            {job.allow_partial ? "on" : "off"} for the job and does not enable a partial commit. The import is
            all-or-nothing.
          </p>

          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            <EntityCounts entities={page.entities} empty="No entities have records to insert." />
            <SkippedSheets sheets={page.skipped_sheets} />
          </div>

          <PreviewExplorer
            jobId={job.id}
            query={query}
            page={page}
            issueResult={issueResult}
            sheetNames={sheetOptions(sheetNames, page.skipped_sheets, page.rows)}
          />

          <section aria-label="Preview actions" className="flex flex-col gap-3 rounded-xl border border-card-border bg-card p-5 shadow-sm">
            <h2 className="text-h4 text-card-foreground">Continue</h2>
            {ready ? (
              <p className="max-w-2xl text-body text-foreground">
                This preview is ready to commit. The next screen asks for confirmation before any records are written.
              </p>
            ) : (
              <p className="max-w-2xl text-body text-foreground">
                Commit is unavailable
                {!page.ready_to_commit ? " because ready to commit is no." : ""}
                {job.status !== "confirmed" ? " This job is not an open confirmed import." : ""}
                {page.blocking_count > 0 ? ` ${formatCount(page.blocking_count)} blocking errors are in this preview.` : ""}
                {page.reject_count > 0 ? ` ${formatCount(page.reject_count)} records were rejected.` : ""}
              </p>
            )}
            <p className="max-w-2xl text-body-sm text-muted-foreground">
              Field mappings are changed on Map. Reconfirming mappings invalidates the current relationship snapshot and
              this preview. Relationship definitions are changed on Relationships.
            </p>
            <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
              {ready ? (
                <Link href={`/imports/${job.id}/result`} className={primaryActionClass}>
                  Continue to commit
                </Link>
              ) : (
                <button type="button" className={cn(primaryActionClass, disabledClass)} disabled>
                  Continue to commit
                </button>
              )}
              {!page.ready_to_commit ? (
                <Link href={`/imports/${job.id}/relationships`} className={secondaryActionClass}>
                  Back to relationships
                </Link>
              ) : null}
              {locked ? (
                <Link href={`/imports/${job.id}/result`} className={secondaryActionClass}>
                  View commit result
                </Link>
              ) : null}
            </div>
          </section>
        </>
      ) : null}
    </div>
  );
}

function GenerateButton({ busy, onGenerate }: { busy: boolean; onGenerate: () => void }) {
  return (
    <button
      type="button"
      className={cn(primaryActionClass, disabledClass)}
      disabled={busy}
      aria-busy={busy}
      onClick={onGenerate}
    >
      {busy ? "Generating preview" : "Generate preview"}
    </button>
  );
}

function PreviewExplorer({
  jobId,
  query,
  page,
  issueResult,
  sheetNames,
}: {
  jobId: string;
  query: PreviewQuery;
  page: PreviewPage;
  issueResult: PlanResult<IssueList>;
  sheetNames: readonly string[];
}) {
  const active: PreviewQuery = { sheet: query.sheet, outcome: query.outcome, limit: page.limit, offset: page.offset };
  const next = nextPreviewQuery(active, page.total);
  const previous = previousPreviewQuery(active);
  const from = page.total === 0 ? 0 : page.offset + 1;
  const to = page.total === 0 ? 0 : Math.min(page.offset + page.rows.length, page.total);
  const filtered = query.sheet !== "" || query.outcome !== "";
  const issueItems = issueResult.ok ? issueResult.data.issues : [];
  const skippedKeys = new Set(page.skipped_sheets);
  const partitioned = partitionIssues(
    issueItems.filter((issue) => !(issue.code === "sheet_skipped" && issue.sheet_name !== null && skippedKeys.has(issue.sheet_name))),
    page.rows,
  );
  const skippedIssues = issueItems.filter(
    (issue) => issue.code === "sheet_skipped" && issue.sheet_name !== null && skippedKeys.has(issue.sheet_name),
  );

  return (
    <section aria-label="Preview rows" className="flex flex-col gap-4">
      <form action={`/imports/${jobId}/preview`} method="get" className="grid grid-cols-1 gap-3 rounded-xl border border-card-border bg-card p-4 shadow-sm sm:grid-cols-4">
        <label className="flex flex-col gap-1 text-caption text-muted-foreground">
          Sheet
          <select name="sheet_name" defaultValue={query.sheet} className="h-10 rounded-lg border border-input bg-surface px-3 text-body text-foreground">
            <option value="">All sheets</option>
            {sheetNames.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-caption text-muted-foreground">
          Outcome
          <select name="outcome" defaultValue={query.outcome} className="h-10 rounded-lg border border-input bg-surface px-3 text-body text-foreground">
            <option value="">All outcomes</option>
            <option value="valid">Valid</option>
            <option value="warning">Warning</option>
            <option value="error">Error</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-caption text-muted-foreground">
          Page size
          <select name="limit" defaultValue={String(query.limit)} className="h-10 rounded-lg border border-input bg-surface px-3 text-body text-foreground">
            <option value="50">50</option>
            <option value="100">100</option>
            <option value="200">200</option>
          </select>
        </label>
        <div className="flex items-end">
          <button type="submit" className={cn(secondaryActionClass, "w-full sm:w-auto")}>
            Apply filters
          </button>
        </div>
      </form>

      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-body-sm text-muted-foreground">
          Showing {formatCount(from)}–{formatCount(to)} of {formatCount(page.total)}
        </p>
        <div className="flex gap-2">
          {previous ? (
            <Link href={previewPath(jobId, previous)} className={secondaryActionClass}>
              Previous
            </Link>
          ) : (
            <span aria-disabled="true" className={cn(secondaryActionClass, "text-disabled-foreground")}>
              Previous
            </span>
          )}
          {next ? (
            <Link href={previewPath(jobId, next)} className={secondaryActionClass}>
              Next
            </Link>
          ) : (
            <span aria-disabled="true" className={cn(secondaryActionClass, "text-disabled-foreground")}>
              Next
            </span>
          )}
        </div>
      </div>

      {!issueResult.ok ? (
        <PlanRecoveryNotice recovery={planRecovery(issueResult.code, jobId, issueResult.message)} />
      ) : null}

      <IssueGroups title="Blocking error details" issues={blockingIssues(partitioned.listed)} empty="No blocking errors outside the current rows." />
      <IssueGroups title="Warning details" issues={warningIssues(partitioned.listed)} empty="No warnings outside the current rows." />
      {skippedIssues.length > 0 ? (
        <section aria-label="Skipped sheet warnings" className="rounded-xl border border-card-border bg-card p-5 shadow-sm">
          <h2 className="text-h4 text-card-foreground">Skipped sheet warnings</h2>
          <ul className="mt-3 flex flex-col gap-3">
            {skippedIssues.map((issue, index) => (
              <li key={`${issue.code}-${issue.sheet_name}-${index}`}>
                <IssueBody issue={issue} />
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {page.rows.length === 0 ? (
        <OverviewEmpty
          icon={FileSearch}
          title={filtered ? "No rows match these filters" : "This preview has no rows"}
          description={
            filtered
              ? "Clear the sheet or outcome filter to see the rest of the current preview."
              : "The current preview did not include any source rows."
          }
        />
      ) : (
        <>
          <div className="hidden overflow-x-auto rounded-xl border border-card-border bg-card shadow-sm md:block">
            <table className="w-full border-collapse text-left">
              <caption className="sr-only">Preview rows for this page</caption>
              <thead className="border-b border-border bg-surface-sunken">
                <tr>
                  {["Sheet", "Row", "Entity", "Identifier", "Outcome", "Action"].map((label) => (
                    <th key={label} scope="col" className="px-3 py-2 text-caption text-muted-foreground">
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {page.rows.map((row) => (
                  <RowTable
                    key={`${row.sheet_name}-${row.source_row}`}
                    row={row}
                    issues={partitioned.attached.get(rowIssueKey(row.sheet_name, row.source_row)) ?? []}
                  />
                ))}
              </tbody>
            </table>
          </div>
          <div className="flex flex-col gap-3 md:hidden">
            {page.rows.map((row) => (
              <RowCard
                key={`${row.sheet_name}-${row.source_row}`}
                row={row}
                issues={partitioned.attached.get(rowIssueKey(row.sheet_name, row.source_row)) ?? []}
              />
            ))}
          </div>
        </>
      )}
    </section>
  );
}

function IssueGroups({ title, issues, empty }: { title: string; issues: ImportIssue[]; empty: string }) {
  return (
    <section aria-label={title} className="rounded-xl border border-card-border bg-card p-5 shadow-sm">
      <h2 className="text-h4 text-card-foreground">{title}</h2>
      {issues.length === 0 ? (
        <p className="mt-2 text-body-sm text-muted-foreground">{empty}</p>
      ) : (
        <ul className="mt-3 flex flex-col gap-3">
          {issues.map((issue, index) => (
            <li key={`${issue.code}-${issue.sheet_name ?? ""}-${issue.source_row ?? "sheet"}-${issue.field_name ?? ""}-${index}`}>
              <IssueBody issue={issue} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function IssueBody({ issue }: { issue: ImportIssue }) {
  const context = [issue.sheet_name, issue.source_row !== null ? `row ${issue.source_row}` : null, issue.field_name]
    .filter(Boolean)
    .join(" · ");
  return (
    <div className="flex flex-col gap-1">
      <div className="flex flex-wrap items-center gap-2">
        <OutcomeBadge outcome={issue.blocks_commit ? "error" : "warning"} />
        <span className="text-caption text-muted-foreground">{severityLabel(issue.severity)}</span>
        <span className="text-mono text-foreground">{issue.code}</span>
      </div>
      {context ? <p className="text-caption text-muted-foreground">{context}</p> : null}
      <p className="text-body-sm text-foreground">{issueExplanation(issue)}</p>
    </div>
  );
}

function RowTable({ row, issues }: { row: PreviewRow; issues: ImportIssue[] }) {
  return (
    <>
      <tr className="border-b border-border">
        <td className="px-3 py-3 text-body-sm text-foreground">{row.sheet_name}</td>
        <td className="px-3 py-3 text-body-sm text-foreground">{formatCount(row.source_row)}</td>
        <td className="px-3 py-3 text-body-sm text-foreground">{row.entity_type ? entityLabel(row.entity_type) : "None"}</td>
        <td className="px-3 py-3 text-body-sm text-foreground">{row.source_identifier ?? "None"}</td>
        <td className="px-3 py-3">
          <OutcomeBadge outcome={row.row_outcome} />
        </td>
        <td className="px-3 py-3 text-body-sm text-foreground">{actionLabel(row.proposed_action)}</td>
      </tr>
      <tr className="border-b border-border">
        <td colSpan={6} className="px-3 py-3">
          <FieldList fields={row.fields} />
          <RowIssues issues={issues} />
        </td>
      </tr>
    </>
  );
}

function RowCard({ row, issues }: { row: PreviewRow; issues: ImportIssue[] }) {
  return (
    <article className="rounded-xl border border-card-border bg-card p-4 shadow-sm">
      <dl className="grid grid-cols-2 gap-3">
        <Field label="Sheet" value={row.sheet_name} />
        <Field label="Row" value={formatCount(row.source_row)} />
        <Field label="Entity" value={row.entity_type ? entityLabel(row.entity_type) : "None"} />
        <Field label="Identifier" value={row.source_identifier ?? "None"} />
        <div>
          <dt className="text-caption text-muted-foreground">Outcome</dt>
          <dd className="mt-1">
            <OutcomeBadge outcome={row.row_outcome} />
          </dd>
        </div>
        <Field label="Action" value={actionLabel(row.proposed_action)} />
      </dl>
      <div className="mt-4">
        <FieldList fields={row.fields} />
        <RowIssues issues={issues} />
      </div>
    </article>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-caption text-muted-foreground">{label}</dt>
      <dd className="mt-1 break-all text-body-sm text-foreground">{value}</dd>
    </div>
  );
}

function FieldList({ fields }: { fields: readonly PreviewField[] }) {
  if (fields.length === 0) {
    return <p className="text-body-sm text-muted-foreground">This row has no fields.</p>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left">
        <caption className="sr-only">Field values</caption>
        <thead>
          <tr>
            {["Field", "Kind", "Source column", "Original value", "Transformed value"].map((label) => (
              <th key={label} scope="col" className="px-2 py-1 text-caption text-muted-foreground">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {fields.map((field) => {
            const differs = transformedDiffers(field);
            return (
              <tr key={`${field.kind}-${field.name}-${field.source_field}`} className="border-t border-border">
                <td className="px-2 py-2 text-body-sm text-foreground">{field.name}</td>
                <td className="px-2 py-2">
                  <span className="inline-flex rounded-md border border-border bg-muted px-2 py-0.5 text-caption text-foreground">
                    {fieldKindLabel(field.kind)}
                  </span>
                </td>
                <td className="px-2 py-2 text-body-sm text-foreground">{field.source_field}</td>
                <td className="px-2 py-2 text-body-sm text-foreground">{formatRawValue(field.raw)}</td>
                <td className="px-2 py-2 text-body-sm text-foreground">
                  {formatFieldValue(field.value)}
                  {differs ? <span className="mt-1 block text-caption text-muted-foreground">Differs from the original value</span> : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function RowIssues({ issues }: { issues: readonly ImportIssue[] }) {
  if (issues.length === 0) return null;
  return (
    <ul className="mt-3 flex flex-col gap-2" aria-label="Issues for this row">
      {issues.map((issue, index) => (
        <li key={`${issue.code}-${issue.field_name ?? ""}-${index}`}>
          <IssueBody issue={issue} />
        </li>
      ))}
    </ul>
  );
}

function OutcomeBadge({ outcome }: { outcome: string }) {
  const tone =
    outcome === "error"
      ? "border-danger-border bg-danger-background text-danger"
      : outcome === "warning"
        ? "border-warning-border bg-warning-background text-warning"
        : "border-success-border bg-success-background text-success";
  return (
    <span className={cn("inline-flex items-center rounded-md border px-2 py-0.5 text-caption", tone)}>
      {outcomeLabel(outcome)}
    </span>
  );
}
