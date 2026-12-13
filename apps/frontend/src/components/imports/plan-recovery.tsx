import Link from "next/link";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import type { PlanRecovery } from "@/lib/imports/plan";
import type { ReactNode } from "react";

export function PlanRecoveryNotice({ recovery, extra }: { recovery: PlanRecovery; extra?: ReactNode }) {
  return (
    <div role="alert" className="rounded-xl border border-card-border bg-card px-5 py-5 shadow-sm">
      <h2 className="text-h4 text-card-foreground">{recovery.title}</h2>
      <p className="mt-2 max-w-2xl text-body text-muted-foreground">{recovery.body}</p>
      {recovery.href && recovery.hrefLabel ? (
        <div className="mt-4">
          <Link href={recovery.href} className={secondaryActionClass}>
            {recovery.hrefLabel}
          </Link>
        </div>
      ) : null}
      {extra ? <div className="mt-4">{extra}</div> : null}
    </div>
  );
}
