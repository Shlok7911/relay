import Link from "next/link";
import { secondaryActionClass } from "@/components/imports/imports-layout";

/**
 * Explains that Imports remains reachable for bookmarks and in-progress jobs,
 * while everyday work should use Knowledge and Data Explorer.
 */
export function LegacyImportsNotice() {
  return (
    <aside
      className="rounded-xl border border-border bg-surface-sunken px-4 py-4 text-body text-foreground"
      aria-label="Legacy Imports notice"
    >
      <p className="text-body">This is a legacy Imports workflow.</p>
      <p className="mt-1 text-body-sm text-muted-foreground">
        Everyday document uploads belong in Knowledge. Spreadsheet datasets belong in Data Explorer. Existing import job
        links still work so in-progress mapping is not interrupted.
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <Link href="/knowledge" className={secondaryActionClass}>
          Go to Knowledge
        </Link>
        <Link href="/data" className={secondaryActionClass}>
          Go to Data Explorer
        </Link>
      </div>
    </aside>
  );
}
