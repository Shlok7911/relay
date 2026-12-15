import type { LucideIcon } from "lucide-react";
import { formatCount } from "@/lib/overview/format";
import type { KpiMetric } from "@/lib/overview/types";

type KpiCardProps = {
  title: string;
  icon: LucideIcon;
  metric: KpiMetric;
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
      <p className={figure.muted ? "text-h2 text-muted-foreground" : "text-h2 text-card-foreground"}>
        {figure.value}
      </p>
      {figure.period ? (
        <p className="text-caption text-muted-foreground">Period: {figure.period}</p>
      ) : null}
      <p className="mt-auto text-body-sm text-muted-foreground">{figure.detail}</p>
    </article>
  );
}

function figureFor(metric: KpiMetric): {
  value: string;
  detail: string;
  muted: boolean;
  period?: string | null;
} {
  if (metric.status === "unavailable") {
    return {
      value: "—",
      detail: metric.detail,
      muted: true,
    };
  }
  if (metric.status === "not_configured") {
    return {
      value: "Not configured",
      detail: metric.detail,
      muted: true,
    };
  }
  if (metric.status === "multi_currency") {
    return {
      value: `${formatCount(metric.currencies.length)} currencies`,
      detail: metric.detail,
      muted: false,
      period: metric.period,
    };
  }
  return {
    value: metric.display,
    detail: metric.detail,
    muted: false,
    period: metric.period ?? null,
  };
}
