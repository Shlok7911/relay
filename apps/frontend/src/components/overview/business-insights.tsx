import { LineChart } from "lucide-react";
import { OverviewEmpty } from "@/components/overview/overview-empty";
import { OverviewPanel } from "@/components/overview/overview-panel";
import type { BusinessInsight } from "@/lib/overview/types";

export function BusinessInsights({ insights }: { insights: BusinessInsight[] }) {
  return (
    <OverviewPanel
      id="business-insights"
      title="Business intelligence"
      description="Grounded totals from existing structured queries. Currencies stay separate unless a reporting currency conversion path is complete."
    >
      <div className="flex flex-col gap-6">
        {insights.map((insight) => (
          <InsightBlock key={insight.status === "ready" ? insight.id : insight.title} insight={insight} />
        ))}
      </div>
    </OverviewPanel>
  );
}

function InsightBlock({ insight }: { insight: BusinessInsight }) {
  if (insight.status === "unavailable") {
    return (
      <OverviewEmpty icon={LineChart} title={insight.title} description={insight.description} />
    );
  }

  return (
    <section aria-labelledby={`insight-${insight.id}`} className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <h3 id={`insight-${insight.id}`} className="text-body text-foreground">
          {insight.title}
          {insight.period ? (
            <span className="text-muted-foreground"> · {insight.period}</span>
          ) : null}
        </h3>
        <p className="text-body-sm text-muted-foreground">{insight.description}</p>
        <p className="text-caption text-muted-foreground">{insight.currencyNote}</p>
      </div>
      <ul className="flex flex-col divide-y divide-border rounded-lg border border-border">
        {insight.rows.map((row) => (
          <li
            key={row.id}
            className="grid gap-1 px-4 py-3 sm:grid-cols-[8rem_minmax(0,1fr)] sm:items-start sm:gap-4"
          >
            <span className="text-body text-foreground">{row.label}</span>
            <span className="min-w-0 text-body-sm text-muted-foreground break-words tabular-nums">
              {row.value}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
