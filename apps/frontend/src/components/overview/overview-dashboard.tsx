import { BookOpen, Database, Landmark, Users } from "lucide-react";
import { BusinessInsights } from "@/components/overview/business-insights";
import { ConnectedDataPanel } from "@/components/overview/connected-data";
import { KpiCard } from "@/components/overview/kpi-card";
import { KnowledgeSnapshotPanel } from "@/components/overview/knowledge-snapshot";
import { OverviewHeader } from "@/components/overview/overview-header";
import { overviewPageClass } from "@/components/overview/overview-layout";
import { QuickActions } from "@/components/overview/quick-actions";
import type { OverviewSnapshot } from "@/lib/overview/types";

export function OverviewDashboard({ data }: { data: OverviewSnapshot }) {
  return (
    <div className={overviewPageClass}>
      <OverviewHeader
        workspaceName={data.workspace.name}
        tagline={data.tagline}
        slug={data.workspace.slug}
      />

      <section aria-labelledby="company-snapshot" className="flex flex-col gap-4">
        <h2 id="company-snapshot" className="sr-only">
          Company snapshot
        </h2>
        <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <li>
            <KpiCard title="Workforce" icon={Users} metric={data.workforce} />
          </li>
          <li>
            <KpiCard title="Financial activity" icon={Landmark} metric={data.financial} />
          </li>
          <li>
            <KpiCard title="Business data" icon={Database} metric={data.businessData} />
          </li>
          <li>
            <KpiCard title="Knowledge" icon={BookOpen} metric={data.knowledge} />
          </li>
        </ul>
      </section>

      <BusinessInsights insights={data.insights} />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <KnowledgeSnapshotPanel state={data.knowledgeSnapshot} />
        <ConnectedDataPanel state={data.connectedData} />
      </div>

      <QuickActions />
    </div>
  );
}
