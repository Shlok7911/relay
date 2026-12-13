import { ArrowRight, Inbox } from "lucide-react";
import Link from "next/link";
import { OverviewEmpty } from "@/components/overview/overview-empty";
import { OverviewPanel } from "@/components/overview/overview-panel";
import { cn } from "@/lib/cn";
import { formatTimestamp, importStatusLabel, importStatusTone, plural } from "@/lib/overview/format";
import type { RecentImportItem, RecentImportsState } from "@/lib/overview/types";

const TONE_CLASS = {
  danger: "border-danger-border bg-danger-background text-danger",
  warning: "border-warning-border bg-warning-background text-warning",
  success: "border-success-border bg-success-background text-success",
  info: "border-info-border bg-info-background text-info",
} as const;

export function RecentImports({ state }: { state: RecentImportsState }) {
  return (
    <OverviewPanel
      id="recent-imports"
      title="Recent imports"
      description="Latest files brought into this workspace."
      action={
        <Link
          href="/imports"
          className="inline-flex items-center gap-1 text-body-sm text-link no-underline hover:underline"
        >
          View all imports
          <ArrowRight className="size-4" aria-hidden="true" />
        </Link>
      }
    >
      {state.status === "empty" ? (
        <OverviewEmpty icon={Inbox} title={state.title} description={state.description} />
      ) : (
        <ul className="flex flex-col">
          {state.items.map((item) => (
            <li key={item.id} className="border-b border-border py-4 last:border-b-0 last:pb-0 first:pt-0">
              <ImportRow item={item} />
            </li>
          ))}
        </ul>
      )}
    </OverviewPanel>
  );
}

function ImportRow({ item }: { item: RecentImportItem }) {
  const meta = [sheetLabel(item.sheetCount), rowLabel(item.rowCount)].filter(Boolean).join(" · ");
  const tone = importStatusTone(item.status);

  return (
    <article className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-start sm:gap-4">
      <div className="min-w-0">
        <h3 className="truncate text-body text-foreground" title={item.filename}>
          {item.filename}
        </h3>
        {meta ? <p className="mt-1 text-body-sm text-muted-foreground">{meta}</p> : null}
        <IssueCounts errors={item.errorCount} warnings={item.warningCount} />
      </div>
      <div className="flex flex-wrap items-center gap-2 sm:justify-end">
        <span
          className={cn(
            "inline-flex items-center rounded-md border px-2 py-0.5 text-caption",
            TONE_CLASS[tone],
          )}
        >
          {importStatusLabel(item.status)}
        </span>
        <time className="text-body-sm text-muted-foreground" dateTime={item.createdAt}>
          {formatTimestamp(item.createdAt)}
        </time>
      </div>
    </article>
  );
}

function IssueCounts({ errors, warnings }: { errors: number | null; warnings: number | null }) {
  if (errors === null && warnings === null) return null;
  return (
    <p className="mt-1 text-body-sm">
      {errors !== null ? <span className="text-danger">{plural(errors, "error")}</span> : null}
      {errors !== null && warnings !== null ? <span className="text-muted-foreground"> · </span> : null}
      {warnings !== null ? <span className="text-warning">{plural(warnings, "warning")}</span> : null}
    </p>
  );
}

function sheetLabel(count: number | null): string {
  return count === null ? "" : plural(count, "sheet");
}

function rowLabel(count: number | null): string {
  return count === null ? "" : plural(count, "row");
}
