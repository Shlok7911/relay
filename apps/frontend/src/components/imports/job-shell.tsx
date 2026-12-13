import { importsPageClass } from "@/components/imports/imports-layout";
import { JobSteps } from "@/components/imports/job-steps";
import { StatusBadge } from "@/components/imports/status-badge";
import { formatCount, formatTimestamp } from "@/lib/overview/format";
import type { WorkflowGates } from "@/lib/imports/plan";
import type { ImportJob } from "@/lib/imports/types";
import type { ReactNode } from "react";

export function JobShell({ job, gates, children }: { job: ImportJob; gates: WorkflowGates; children: ReactNode }) {
  return (
    <div className={importsPageClass}>
      <header className="flex flex-col gap-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-label text-muted-foreground uppercase">Import</p>
            <h1 className="mt-2 truncate text-h2 text-foreground" title={job.filename}>
              {job.filename}
            </h1>
          </div>
          <StatusBadge status={job.status} />
        </div>
        <dl className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3 lg:grid-cols-4">
          <Meta label="Job ID" value={job.id} mono />
          <Meta label="Created" value={formatTimestamp(job.created_at)} />
          <Meta label="Sheets" value={formatCount(job.sheet_count)} />
          <Meta label="Rows" value={formatCount(job.row_count)} />
          <Meta label="Columns" value={formatCount(job.column_count)} />
          <Meta label="Mapping revision" value={formatCount(job.mapping_revision)} />
        </dl>
      </header>
      <JobSteps job={job} gates={gates} />
      {children}
    </div>
  );
}

function Meta({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="min-w-0">
      <dt className="text-caption text-muted-foreground">{label}</dt>
      <dd className={mono ? "mt-1 break-all text-mono text-foreground" : "mt-1 text-body text-foreground"}>{value}</dd>
    </div>
  );
}
