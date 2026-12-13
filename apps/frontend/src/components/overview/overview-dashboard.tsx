import { Cable, ClipboardCheck, Database, Files } from "lucide-react";
import { AttentionPanel } from "@/components/overview/attention-panel";
import { DistributionPanel } from "@/components/overview/distribution-panel";
import { KpiCard } from "@/components/overview/kpi-card";
import { OverviewHeader } from "@/components/overview/overview-header";
import { overviewPageClass } from "@/components/overview/overview-layout";
import { QuickActions } from "@/components/overview/quick-actions";
import { RecentImports } from "@/components/overview/recent-imports";
import type { OverviewSnapshot } from "@/lib/overview/types";

export function OverviewDashboard({ data }: { data: OverviewSnapshot }) {
  return (
    <div className={overviewPageClass}>
      <OverviewHeader workspaceName={data.workspace.name} />
      <section aria-labelledby="key-figures" className="flex flex-col gap-4">
        <h2 id="key-figures" className="sr-only">
          Key figures
        </h2>
        <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <li>
            <KpiCard title="Total records" icon={Database} metric={data.records} />
          </li>
          <li>
            <KpiCard title="Import jobs" icon={Files} metric={data.importJobs} />
          </li>
          <li>
            <KpiCard title="Data quality" icon={ClipboardCheck} metric={data.quality} />
          </li>
          <li>
            <KpiCard title="Data sources" icon={Cable} metric={data.sources} />
          </li>
        </ul>
      </section>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <DistributionPanel state={data.distribution} />
        <AttentionPanel state={data.attention} />
      </div>
      <RecentImports state={data.recentImports} />
      <QuickActions />
    </div>
  );
}
