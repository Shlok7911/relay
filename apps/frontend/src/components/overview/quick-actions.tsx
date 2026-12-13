import { ArrowRight, Database, Sparkles, Upload, type LucideIcon } from "lucide-react";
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
          <ActionLink href="/data" icon={Database} label="Explore data" detail="Open the data explorer" />
        </li>
        <li>
          <button
            type="button"
            disabled
            className="flex h-full w-full cursor-not-allowed items-center gap-3 rounded-xl border border-border bg-surface-secondary p-4 text-left disabled:opacity-100"
          >
            <ActionIcon icon={Sparkles} muted />
            <span className="min-w-0 flex-1">
              <span className="block text-body text-foreground">AI Assistant</span>
              <span className="block text-caption text-muted-foreground">Not available yet</span>
            </span>
            <span className="rounded-md bg-muted px-1.5 py-0.5 text-caption text-muted-foreground">Soon</span>
          </button>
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
  href: "/imports/new" | "/data";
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

function ActionIcon({ icon: Icon, muted = false }: { icon: LucideIcon; muted?: boolean }) {
  return (
    <span
      className={
        muted
          ? "flex size-10 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground"
          : "flex size-10 shrink-0 items-center justify-center rounded-lg bg-accent text-accent-foreground"
      }
    >
      <Icon className="size-5" aria-hidden="true" />
    </span>
  );
}
