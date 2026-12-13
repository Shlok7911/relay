import { Rows3 } from "lucide-react";
import { OverviewEmpty } from "@/components/overview/overview-empty";
import { OverviewPanel } from "@/components/overview/overview-panel";
import { formatCount } from "@/lib/overview/format";
import type { DistributionItem, DistributionState } from "@/lib/overview/types";

export function DistributionPanel({ state }: { state: DistributionState }) {
  return (
    <OverviewPanel
      id="workspace-data"
      title="Workspace data"
      description="Committed records across canonical entities."
    >
      {state.status === "unavailable" ? (
        <OverviewEmpty icon={Rows3} title={state.title} description={state.description} />
      ) : (
        <DistributionBars items={state.items} />
      )}
    </OverviewPanel>
  );
}

function DistributionBars({ items }: { items: DistributionItem[] }) {
  const ranked = [...items].sort((left, right) => right.count - left.count || left.label.localeCompare(right.label));
  const max = Math.max(...ranked.map((item) => item.count), 0);

  if (ranked.length === 0) {
    return (
      <OverviewEmpty
        icon={Rows3}
        title="No distribution to show"
        description="Record counts by canonical entity are not available for this workspace."
      />
    );
  }

  return (
    <ul className="flex flex-col gap-4">
      {ranked.map((item) => {
        const width = max === 0 || item.count === 0 ? 0 : Math.max(2, Math.round((item.count / max) * 100));
        return (
          <li key={item.entity} className="min-w-0">
            <div className="mb-2 flex items-baseline justify-between gap-3">
              <span className="min-w-0 truncate text-body text-foreground">{item.label}</span>
              <span className="shrink-0 text-body-sm text-muted-foreground tabular-nums">
                {formatCount(item.count)}
              </span>
            </div>
            <div className="h-2 overflow-hidden rounded-full bg-muted" aria-hidden="true">
              <div className="h-full rounded-full bg-primary" style={{ width: `${width}%` }} />
            </div>
          </li>
        );
      })}
    </ul>
  );
}
