import { Building2, Sparkles } from "lucide-react";
import Link from "next/link";
import { primaryActionClass } from "@/components/overview/overview-layout";

export function OverviewHeader({
  workspaceName,
  tagline,
  slug,
}: {
  workspaceName: string;
  tagline: string;
  slug?: string | null;
}) {
  return (
    <header className="flex flex-col gap-5 sm:flex-row sm:items-end sm:justify-between">
      <div className="flex min-w-0 flex-col gap-3">
        <p className="text-label text-muted-foreground uppercase">Company overview</p>
        <div className="flex max-w-3xl flex-col gap-2">
          <h1 className="text-h1 text-foreground">{workspaceName}</h1>
          <p className="text-body-lg text-muted-foreground">{tagline}</p>
        </div>
        <p className="inline-flex w-fit max-w-full items-center gap-2 rounded-lg bg-accent px-3 py-1.5 text-body text-accent-foreground">
          <Building2 className="size-4 shrink-0" aria-hidden="true" />
          <span className="sr-only">Active workspace: </span>
          <span className="truncate">{slug ? `${workspaceName} · ${slug}` : workspaceName}</span>
        </p>
      </div>
      <Link href="/assistant" className={`${primaryActionClass} w-full sm:w-auto`}>
        <Sparkles className="size-4" aria-hidden="true" />
        Ask Assistant
      </Link>
    </header>
  );
}
