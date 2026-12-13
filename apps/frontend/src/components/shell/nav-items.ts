import {
  BookOpen,
  Database,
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

export const NAV_ITEMS: NavItem[] = [
  {
    href: "/overview",
    label: "Overview",
    description: "Your workspace at a glance.",
    icon: LayoutDashboard,
  },
  {
    href: "/knowledge",
    label: "Knowledge",
    description: "Upload policies and vendor documents for the assistant.",
    icon: BookOpen,
  },
  {
    href: "/imports",
    label: "Imports",
    description: "Upload a file and inspect the sheets Relay found.",
    icon: Upload,
  },
  {
    href: "/data",
    label: "Data Explorer",
    description: "Workspace records will appear here.",
    icon: Database,
  },
  {
    href: "/assistant",
    label: "AI Assistant",
    description: "Ask a question about the documents in this workspace.",
    icon: Sparkles,
  },
  {
    href: "/settings",
    label: "Settings",
    description: "Workspace preferences will appear here.",
    icon: Settings,
  },
];

export function getNavItem(href: string): NavItem {
  const item = NAV_ITEMS.find((entry) => entry.href === href);
  if (!item) {
    throw new Error(`Missing navigation entry for ${href}`);
  }
  return item;
}

export function titleForPath(pathname: string): string {
  const exact = NAV_ITEMS.find((item) => item.href === pathname);
  if (exact) return exact.label;
  if (pathname === "/imports/new" || pathname.startsWith("/imports/")) return "Imports";
  if (pathname.startsWith("/knowledge/")) return "Knowledge";
  return "Not found";
}
