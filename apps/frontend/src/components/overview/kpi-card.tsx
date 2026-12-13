import type { LucideIcon } from "lucide-react";
import { formatCount, plural } from "@/lib/overview/format";
import type { CountMetric, QualityMetric, RecordsMetric } from "@/lib/overview/types";

type KpiCardProps = {
  title: string;
  icon: LucideIcon;
  metric: RecordsMetric | CountMetric | QualityMetric;
};

export function KpiCard({ title, icon: Icon, metric }: KpiCardProps) {
  const figure = figureFor(metric);

  return (
    <article className="flex h-full flex-col gap-3 rounded-xl border border-card-border bg-card p-5 shadow-sm">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-label text-muted-foreground uppercase">{title}</h3>
        <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-accent text-accent-foreground">
          <Icon className="size-4" aria-hidden="true" />
        </span>
      </div>
      <p className={figure.unavailable ? "text-h2 text-muted-foreground" : "text-h2 text-card-foreground"}>
        {figure.unavailable ? (
          <>
            <span aria-hidden="true">—</span>
            <span className="sr-only">Unavailable</span>
          </>
        ) : (
          figure.value
        )}
      </p>
      <p className="mt-auto text-body-sm text-muted-foreground">{figure.detail}</p>
    </article>
  );
}

function figureFor(metric: RecordsMetric | CountMetric | QualityMetric): {
  value: string;
  detail: string;
  unavailable: boolean;
} {
  if (metric.status === "unavailable") {
    return {
      value: "—",
      detail: metric.detail,
      unavailable: true,
    };
  }
  if ("errors" in metric) {
    return {
      value: plural(metric.errors, "error"),
      detail: plural(metric.warnings, "warning"),
      unavailable: false,
    };
  }
  if ("entityTypeCount" in metric) {
    const types =
      metric.entityTypeCount === null ? metric.detail : plural(metric.entityTypeCount, "entity type");
    return { value: formatCount(metric.value), detail: types, unavailable: false };
  }
  return { value: formatCount(metric.value), detail: metric.detail, unavailable: false };
}
