import type { Metadata } from "next";
import { OverviewDashboard } from "@/components/overview/overview-dashboard";
import { OverviewErrorPanel } from "@/components/overview/overview-error-panel";
import { getNavItem } from "@/components/shell/nav-items";
import { loadOverview } from "@/lib/overview/load-overview";

const page = getNavItem("/overview");

export const metadata: Metadata = {
  title: page.label,
  description: "Company knowledge and business data at a glance.",
};

export default async function OverviewPage() {
  const result = await loadOverview();
  if (!result.ok) {
    return <OverviewErrorPanel message={result.message} />;
  }
  return <OverviewDashboard data={result.data} />;
}
