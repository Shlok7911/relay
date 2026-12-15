import { ArrowRight, BookOpen } from "lucide-react";
import Link from "next/link";
import { OverviewEmpty } from "@/components/overview/overview-empty";
import { OverviewPanel } from "@/components/overview/overview-panel";
import { formatCount, formatTimestamp, plural } from "@/lib/overview/format";
import type { KnowledgeSnapshot } from "@/lib/overview/types";

export function KnowledgeSnapshotPanel({ state }: { state: KnowledgeSnapshot }) {
  return (
    <OverviewPanel
      id="knowledge-snapshot"
      title="Knowledge"
      description="Indexed documents available to the Assistant."
      action={
        <Link
          href="/knowledge"
          className="inline-flex items-center gap-1 text-body-sm text-link no-underline hover:underline"
        >
          Browse Knowledge
          <ArrowRight className="size-4" aria-hidden="true" />
        </Link>
      }
    >
      {state.status === "unavailable" ? (
        <OverviewEmpty icon={BookOpen} title={state.title} description={state.description} />
      ) : (
        <div className="flex flex-col gap-5">
          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat label="Indexed" value={formatCount(state.indexedCount)} />
            <Stat label="Total uploaded" value={formatCount(state.totalCount)} />
            <Stat label="Processing" value={formatCount(state.processingCount)} />
            <Stat label="Failed" value={formatCount(state.failedCount)} />
          </dl>

          {state.types.length > 0 ? (
            <div>
              <h3 className="text-label text-muted-foreground uppercase">Document types</h3>
              <ul className="mt-2 flex flex-wrap gap-2">
                {state.types.map((type) => (
                  <li
                    key={type.label}
                    className="rounded-md border border-border bg-surface px-2.5 py-1 text-caption text-foreground"
                  >
                    {type.label} · {formatCount(type.count)}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          <div>
            <h3 className="text-label text-muted-foreground uppercase">Recently added</h3>
            {state.recent.length === 0 ? (
              <p className="mt-2 text-body-sm text-muted-foreground">
                No document timestamps are available to rank recent uploads.
              </p>
            ) : (
              <ul className="mt-2 flex flex-col">
                {state.recent.map((doc) => (
                  <li
                    key={doc.id}
                    className="flex flex-wrap items-baseline justify-between gap-2 border-b border-border py-3 last:border-b-0 last:pb-0 first:pt-0"
                  >
                    <span className="min-w-0 truncate text-body text-foreground" title={doc.filename}>
                      {doc.filename}
                    </span>
                    <span className="shrink-0 text-caption text-muted-foreground">
                      {doc.status}
                      {doc.createdAt ? ` · ${formatTimestamp(doc.createdAt)}` : ""}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            <p className="mt-3 text-caption text-muted-foreground">
              Indexed means status ready ({plural(state.indexedCount, "document")}). Uploaded totals
              include processing and failed files.
            </p>
          </div>
        </div>
      )}
    </OverviewPanel>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-border bg-surface px-3 py-2">
      <dt className="text-caption text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-body text-foreground tabular-nums">{value}</dd>
    </div>
  );
}
