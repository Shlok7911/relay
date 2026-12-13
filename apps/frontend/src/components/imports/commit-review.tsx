"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ImportBreadcrumbs } from "@/components/imports/import-breadcrumbs";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import { CountCard, EntityCounts, SkippedSheets } from "@/components/imports/plan-figures";
import { PlanRecoveryNotice } from "@/components/imports/plan-recovery";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { cn } from "@/lib/cn";
import { commitOnce } from "@/lib/imports/plan-client";
import {
  blockingIssues,
  commitButtonMode,
  issueExplanation,
  planRecovery,
  severityLabel,
  type CommitSummary,
  type IssueList,
  type PlanResult,
  type PreviewPage,
} from "@/lib/imports/plan";
import type { ImportJob } from "@/lib/imports/types";
import { formatCount, formatTimestamp, importStatusLabel } from "@/lib/overview/format";
import type { RelayFailure } from "@/lib/api/errors";

const disabledClass = "disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground";

export function CommitReview({
  job,
  preview,
  issues,
  committed,
  initialFailure = null,
}: {
  job: ImportJob;
  preview: PlanResult<PreviewPage> | null;
  issues: PlanResult<IssueList> | null;
  committed: PlanResult<CommitSummary> | null;
  initialFailure?: RelayFailure | null;
}) {
  const lock = useRef({ held: false });
  const [phase, setPhase] = useState<"confirm" | "committing" | "committed">(
    job.status === "committed" || committed?.ok ? "committed" : "confirm",
  );
  const [summary, setSummary] = useState<CommitSummary | null>(committed?.ok ? committed.data : null);
  const [failure, setFailure] = useState<RelayFailure | null>(
    committed && !committed.ok ? committed : initialFailure,
  );

  const previewPage = preview?.ok ? preview.data : null;
  const buttonMode = commitButtonMode({
    status: job.status,
    phase,
    preview: previewPage,
    failureCode: failure?.code ?? null,
  });

  async function onCommit() {
    if (buttonMode !== "enabled" && buttonMode !== "retry") return;
    setPhase("committing");
    setFailure(null);
    const result = await commitOnce(job.id, lock.current);
    if (!result.ok && result.code === "duplicate_submit") return;
    if (!result.ok) {
      setFailure(result);
      setPhase("confirm");
      setSummary(null);
      return;
    }
    setSummary(result.data);
    setFailure(null);
    setPhase("committed");
  }

  if (phase === "committed") {
    if (!summary) {
      const recovery = planRecovery(failure?.code ?? "request_failed", job.id, failure?.message ?? "The commit summary could not be loaded.");
      return (
        <div className="flex flex-col gap-6">
          <CommitHeader job={job} title="Commit import" />
          <PlanRecoveryNotice recovery={recovery} />
        </div>
      );
    }
    return (
      <div className="flex flex-col gap-6">
        <CommitHeader job={job} title="Import committed" />
        <CommittedResult summary={summary} />
      </div>
    );
  }

  const recovery = failure ? planRecovery(failure.code, job.id, failure.message) : null;
  const blockers = issues?.ok ? blockingIssues(issues.data.issues) : [];

  return (
    <div className="flex flex-col gap-6" aria-busy={phase === "committing"}>
      <CommitHeader job={job} title="Commit import" />
      <section className="rounded-xl border border-card-border bg-card p-5 shadow-sm">
        <h2 className="text-h3 text-card-foreground">Confirm commit</h2>
        <p className="mt-2 max-w-3xl text-body text-muted-foreground">
          This operation inserts records. It does not update existing identifiers. It runs as one transaction: every
          accepted record is written, or none of them are.
        </p>
        {phase === "committing" ? (
          <p role="status" className="mt-3 text-body text-foreground">
            Committing records. Waiting for the server. This does not show a progress percentage.
          </p>
        ) : null}
        {job.status === "committing" ? (
          <p className="mt-3 text-body text-foreground">
            This import is already being committed. Refresh after it finishes. A second commit is not available while
            the job is locked.
          </p>
        ) : null}
      </section>

      {preview && !preview.ok ? (
        <PlanRecoveryNotice recovery={planRecovery(preview.code, job.id, preview.message)} />
      ) : null}
      {recovery ? <PlanRecoveryNotice recovery={recovery} /> : null}
      {issues && !issues.ok ? <PlanRecoveryNotice recovery={planRecovery(issues.code, job.id, issues.message)} /> : null}

      {previewPage ? (
        <>
          <section aria-label="Commit confirmation" className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <CountCard label="Records to insert" value={previewPage.insert_count} detail="Taken from the current preview." />
            <CountCard label="Warnings" value={previewPage.warning_count} detail="Warnings do not prevent commit." />
            <CountCard label="Blocking errors" value={previewPage.blocking_count} detail="Blocking errors prevent commit." />
            <CountCard label="Rejected records" value={previewPage.reject_count} detail="Rejected records prevent commit." />
          </section>
          <p className="max-w-3xl text-body-sm text-muted-foreground">
            Mapping revision {formatCount(previewPage.mapping_revision)}. Schema version {previewPage.schema_version}.
            Update count {formatCount(previewPage.update_count)}. Unchanged count {formatCount(previewPage.unchanged_count)}.
            Allow partial is {job.allow_partial ? "on" : "off"} and does not enable a partial commit. Ready to commit is{" "}
            {previewPage.ready_to_commit ? "yes" : "no"}.
          </p>
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            <EntityCounts entities={previewPage.entities} empty="No entities have records to insert." />
            <SkippedSheets sheets={previewPage.skipped_sheets} />
          </div>
        </>
      ) : null}

      {blockers.length > 0 ? (
        <section aria-label="Blocking errors" className="rounded-xl border border-danger-border bg-danger-subtle p-5">
          <h2 className="text-h4 text-foreground">Blocking errors</h2>
          <ul className="mt-3 flex flex-col gap-3">
            {blockers.map((issue, index) => (
              <li key={`${issue.code}-${issue.sheet_name ?? ""}-${issue.source_row ?? ""}-${index}`} className="text-body-sm text-foreground">
                <span className="text-mono">{issue.code}</span>
                <span className="mx-2 text-muted-foreground">{severityLabel(issue.severity)}</span>
                {issueExplanation(issue)}
              </li>
            ))}
          </ul>
          <div className="mt-4">
            <Link href={`/imports/${job.id}/preview`} className={secondaryActionClass}>
              Review preview
            </Link>
          </div>
        </section>
      ) : null}

      <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
        {buttonMode === "hidden" ? null : (
          <button
            type="button"
            className={cn(primaryActionClass, disabledClass)}
            disabled={buttonMode === "disabled"}
            onClick={onCommit}
          >
            {phase === "committing" ? "Committing" : buttonMode === "retry" ? "Try commit again" : "Commit import"}
          </button>
        )}
        {job.status === "committing" ? <RefreshStatus /> : null}
      </div>
    </div>
  );
}

function CommitHeader({ job, title }: { job: ImportJob; title: string }) {
  return (
    <header className="flex flex-col gap-3">
      <ImportBreadcrumbs job={job} current="Commit" />
      <h2 className="text-h2 text-foreground">{title}</h2>
    </header>
  );
}

function RefreshStatus() {
  const router = useRouter();
  return (
    <button type="button" className={secondaryActionClass} onClick={() => router.refresh()}>
      Refresh status
    </button>
  );
}

function CommittedResult({ summary }: { summary: CommitSummary }) {
  return (
    <div className="flex flex-col gap-6">
      <section className="rounded-xl border border-success-border bg-success-subtle px-5 py-5">
        <p className="max-w-3xl text-body text-foreground" role="status">
          {importStatusLabel(summary.status)}. The records in this summary have been committed. This page is read-only.
        </p>
        <dl className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <dt className="text-caption text-muted-foreground">Imported at</dt>
            <dd className="mt-1 text-body text-foreground">{summary.imported_at ? formatTimestamp(summary.imported_at) : "None"}</dd>
          </div>
          <div>
            <dt className="text-caption text-muted-foreground">Schema version</dt>
            <dd className="mt-1 text-body text-foreground">{summary.schema_version || "None"}</dd>
          </div>
          <div>
            <dt className="text-caption text-muted-foreground">Mapping revision</dt>
            <dd className="mt-1 text-body text-foreground">{formatCount(summary.mapping_revision)}</dd>
          </div>
          <div>
            <dt className="text-caption text-muted-foreground">Status</dt>
            <dd className="mt-1 text-body text-foreground">{summary.status}</dd>
          </div>
        </dl>
      </section>
      <section aria-label="Committed totals" className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <CountCard label="Records inserted" value={summary.inserted_count} detail="Taken from the commit summary." />
        <CountCard label="Warnings" value={summary.warning_count} detail="Warnings were recorded and did not block this commit." />
      </section>
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <EntityCounts entities={summary.entities} empty="No entities were inserted." />
        <SkippedSheets sheets={summary.skipped_sheets} />
      </div>
    </div>
  );
}
