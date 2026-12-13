import Link from "next/link";
import type { ImportJob } from "@/lib/imports/types";

export function ImportBreadcrumbs({ job, current }: { job: ImportJob; current: string }) {
  return (
    <nav aria-label="Breadcrumb">
      <ol className="flex flex-wrap items-center gap-2 text-body-sm">
        <li>
          <Link href="/imports" className="text-muted-foreground no-underline hover:text-foreground">
            Imports
          </Link>
        </li>
        <li aria-hidden="true" className="text-muted-foreground">
          /
        </li>
        <li className="min-w-0">
          <Link
            href={`/imports/${job.id}/inspect`}
            className="text-muted-foreground no-underline hover:text-foreground"
            title={job.filename}
          >
            {job.filename}
          </Link>
        </li>
        <li aria-hidden="true" className="text-muted-foreground">
          /
        </li>
        <li aria-current="page" className="text-foreground">
          {current}
        </li>
      </ol>
    </nav>
  );
}
