import { Building2, Upload } from "lucide-react";
import Link from "next/link";
import { primaryActionClass } from "@/components/overview/overview-layout";

export function OverviewHeader({ workspaceName }: { workspaceName: string }) {
  return (
    <header className="flex flex-col gap-5 sm:flex-row sm:items-end sm:justify-between">
      <div className="flex min-w-0 flex-col gap-3">
        <p className="text-label text-muted-foreground uppercase">Workspace</p>
        <div className="flex max-w-2xl flex-col gap-2">
          <h1 className="text-h1 text-foreground">Overview</h1>
          <p className="text-body-lg text-muted-foreground">Your workspace at a glance.</p>
        </div>
        <p className="inline-flex w-fit max-w-full items-center gap-2 rounded-lg bg-accent px-3 py-1.5 text-body text-accent-foreground">
          <Building2 className="size-4 shrink-0" aria-hidden="true" />
          <span className="sr-only">Active workspace: </span>
          <span className="truncate">{workspaceName}</span>
        </p>
      </div>
      <Link href="/imports/new" className={`${primaryActionClass} w-full sm:w-auto`}>
        <Upload className="size-4" aria-hidden="true" />
        New import
      </Link>
    </header>
  );
}
