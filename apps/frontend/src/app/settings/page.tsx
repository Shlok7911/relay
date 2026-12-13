import type { Metadata } from "next";
import { PagePlaceholder } from "@/components/shell/page-placeholder";
import { getNavItem } from "@/components/shell/nav-items";

const page = getNavItem("/settings");

export const metadata: Metadata = {
  title: page.label,
};

export default function SettingsPage() {
  return <PagePlaceholder title={page.label} description={page.description} />;
}
