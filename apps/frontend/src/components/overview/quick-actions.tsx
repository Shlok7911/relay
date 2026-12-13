import { ArrowRight, BookOpen, Sparkles, Upload, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { OverviewPanel } from "@/components/overview/overview-panel";

export function QuickActions() {
  return (
    <OverviewPanel id="quick-actions" title="Quick actions" description="Where to go next in this workspace.">
      <ul className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <li>
          <ActionLink href="/imports/new" icon={Upload} label="New import" detail="Upload a CSV or Excel workbook" />
        </li>
        <li>
          <ActionLink href="/knowledge" icon={BookOpen} label="Knowledge" detail="Upload a policy or vendor document" />
        </li>
        <li>
          <ActionLink href="/assistant" icon={Sparkles} label="AI Assistant" detail="Ask about uploaded documents" />
        </li>
      </ul>
    </OverviewPanel>
  );
}

function ActionLink({
  href,
  icon,
  label,
  detail,
}: {
  href: "/imports/new" | "/knowledge" | "/assistant";
  icon: LucideIcon;
  label: string;
  detail: string;
}) {
  return (
    <Link
      href={href}
      className="flex h-full items-center gap-3 rounded-xl border border-card-border bg-surface p-4 no-underline transition-colors duration-fast ease-standard hover:bg-muted"
    >
      <ActionIcon icon={icon} />
      <span className="min-w-0 flex-1">
        <span className="block text-body text-foreground">{label}</span>
        <span className="block text-caption text-muted-foreground">{detail}</span>
      </span>
      <ArrowRight className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
    </Link>
  );
}

function ActionIcon({ icon: Icon }: { icon: LucideIcon }) {
  return (
    <span className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-accent text-accent-foreground">
      <Icon className="size-5" aria-hidden="true" />
    </span>
  );
}
