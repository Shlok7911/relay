import type { Metadata } from "next";
import { Inbox } from "lucide-react";
import Link from "next/link";
import { LegacyImportsNotice } from "@/components/imports/legacy-imports-notice";
import { importsPageClass } from "@/components/imports/imports-layout";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { getNavItem } from "@/components/shell/nav-items";

const page = getNavItem("/imports");

export const metadata: Metadata = {
  title: page.label,
  description: page.description,
};

export default function ImportsPage() {
  return (
    <div className={importsPageClass}>
      <LegacyImportsNotice />
      <header className="flex flex-col gap-5 sm:flex-row sm:items-end sm:justify-between">
        <div className="flex max-w-2xl flex-col gap-2">
          <h1 className="text-h1 text-foreground">Imports</h1>
          <p className="text-body-lg text-muted-foreground">
            Legacy spreadsheet import and mapping workflow. Prefer Data Explorer for new dataset uploads.
          </p>
        </div>
        <Link href="/imports/new" className={`${primaryActionClass} w-full sm:w-auto`}>
          Continue legacy import
        </Link>
      </header>
      <section aria-labelledby="import-history" className="rounded-xl border border-card-border bg-card shadow-sm">
        <div className="border-b border-border px-5 py-4">
          <h2 id="import-history" className="text-h4 text-card-foreground">
            Import history
          </h2>
        </div>
        <div className="px-5 py-5">
          <div className="flex flex-col items-start gap-3 rounded-lg border border-dashed border-border-strong bg-surface-sunken px-4 py-8">
            <span className="flex size-10 items-center justify-center rounded-lg bg-accent text-accent-foreground">
              <Inbox className="size-5" aria-hidden="true" />
            </span>
            <div className="flex max-w-xl flex-col gap-1">
              <p className="text-body text-foreground">Import history is not available</p>
              <p className="text-body-sm text-muted-foreground">
                This workspace cannot list previous import jobs yet. Use Data Explorer for new spreadsheets, or continue a
                legacy import if you already have a job link.
              </p>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
