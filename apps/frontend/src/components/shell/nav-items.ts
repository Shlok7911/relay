import {
  BookOpen,
  Database,
  GitBranch,
  LayoutDashboard,
  Settings,
  Sparkles,
  Upload,
  type LucideIcon,
} from "lucide-react";

export type NavItem = {
  href: string;
  label: string;
  description: string;
  icon: LucideIcon;
  soon?: boolean;
};

/** Primary product navigation shown in the application shell. */
export const NAV_ITEMS: NavItem[] = [
  {
    href: "/overview",
    label: "Overview",
    description: "Company knowledge and business data at a glance.",
    icon: LayoutDashboard,
  },
  {
    href: "/assistant",
    label: "Assistant",
    description: "Ask questions naturally. Relay searches documents and business data automatically.",
    icon: Sparkles,
  },
  {
    href: "/knowledge",
    label: "Knowledge",
    description: "Upload policies and vendor documents for the assistant.",
    icon: BookOpen,
  },
  {
    href: "/data",
    label: "Data Explorer",
    description: "Upload CSV and Excel datasets, inspect schemas, and review data quality.",
    icon: Database,
  },
  {
    href: "/relationships",
    label: "Relationships",
    description: "See how information across company datasets is connected.",
    icon: GitBranch,
  },
];

/**
 * Pages that remain reachable by URL but are not part of the primary navigation.
 * Used for metadata and header titles only.
 */
const AUXILIARY_PAGES: NavItem[] = [
  {
    href: "/imports",
    label: "Imports",
    description: "Legacy spreadsheet import workflow. Prefer Knowledge and Data Explorer for everyday work.",
    icon: Upload,
  },
  {
    href: "/settings",
    label: "Settings",
    description: "Workspace preferences will appear here.",
    icon: Settings,
  },
];

export function getNavItem(href: string): NavItem {
  const item = NAV_ITEMS.find((entry) => entry.href === href) ?? AUXILIARY_PAGES.find((entry) => entry.href === href);
  if (!item) {
    throw new Error(`Missing navigation entry for ${href}`);
  }
  return item;
}

export function titleForPath(pathname: string): string {
  const exact = NAV_ITEMS.find((item) => item.href === pathname);
  if (exact) return exact.label;
  if (pathname === "/imports/new" || pathname.startsWith("/imports/")) return "Imports";
  if (pathname === "/imports") return "Imports";
  if (pathname.startsWith("/knowledge/")) return "Knowledge";
  if (pathname.startsWith("/data/")) return "Data Explorer";
  if (pathname.startsWith("/relationships")) return "Relationships";
  if (pathname.startsWith("/settings")) return "Settings";
  const auxiliary = AUXILIARY_PAGES.find((item) => item.href === pathname);
  if (auxiliary) return auxiliary.label;
  return "Not found";
}

/** Labels of items shown in the primary sidebar (for tests). */
export function primaryNavLabels(): string[] {
  return NAV_ITEMS.map((item) => item.label);
}
