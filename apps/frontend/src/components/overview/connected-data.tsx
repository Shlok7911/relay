import { ArrowRight, Database } from "lucide-react";
import Link from "next/link";
import { OverviewEmpty } from "@/components/overview/overview-empty";
import { OverviewPanel } from "@/components/overview/overview-panel";
import { cn } from "@/lib/cn";
import { formatCount, formatTimestamp, plural } from "@/lib/overview/format";
import type { ConnectedDataState } from "@/lib/overview/types";

const STATUS_TONE: Record<string, string> = {
  ready: "border-success-border bg-success-background text-success",
  failed: "border-danger-border bg-danger-background text-danger",
  processing: "border-warning-border bg-warning-background text-warning",
};

export function ConnectedDataPanel({ state }: { state: ConnectedDataState }) {
  return (
    <OverviewPanel
      id="connected-data"
      title="Your connected data"
      description="Datasets available in this workspace. No fabricated activity feed — only inventory the API can list."
      action={
        <div className="flex flex-wrap gap-3">
          <Link
            href="/data"
            className="inline-flex items-center gap-1 text-body-sm text-link no-underline hover:underline"
          >
            Explore datasets
            <ArrowRight className="size-4" aria-hidden="true" />
          </Link>
          <Link
            href="/relationships"
            className="inline-flex items-center gap-1 text-body-sm text-link no-underline hover:underline"
          >
            View relationships
            <ArrowRight className="size-4" aria-hidden="true" />
          </Link>
        </div>
      }
    >
      {state.status === "unavailable" || state.status === "empty" ? (
        <OverviewEmpty icon={Database} title={state.title} description={state.description} />
      ) : (
        <div className="flex flex-col gap-4">
          <p className="text-body-sm text-muted-foreground">
            {plural(state.datasetCount, "dataset")} · {plural(state.recordCount, "record")}
            {state.relationshipCount !== null
              ? ` · ${plural(state.relationshipCount, "relationship")}`
              : ""}
          </p>
          <ul className="flex flex-col">
            {state.datasets.map((dataset) => (
              <li
                key={dataset.id}
                className="grid gap-2 border-b border-border py-3 last:border-b-0 last:pb-0 first:pt-0 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center"
              >
                <div className="min-w-0">
                  <p className="truncate text-body text-foreground" title={dataset.name}>
                    {dataset.label}
                  </p>
                  <p className="mt-1 text-caption text-muted-foreground">
                    {plural(dataset.rowCount, "row")}
                    {dataset.uploadedAt ? ` · updated ${formatTimestamp(dataset.uploadedAt)}` : ""}
                  </p>
                </div>
                <span
                  className={cn(
                    "inline-flex w-fit items-center rounded-md border px-2 py-0.5 text-caption capitalize",
                    STATUS_TONE[dataset.status] ?? "border-border bg-muted text-muted-foreground",
                  )}
                >
                  {dataset.status}
                </span>
              </li>
            ))}
          </ul>
          {state.datasetCount > state.datasets.length ? (
            <p className="text-caption text-muted-foreground">
              Showing {formatCount(state.datasets.length)} of {formatCount(state.datasetCount)}{" "}
              datasets by row count.
            </p>
          ) : null}
        </div>
      )}
    </OverviewPanel>
  );
}
