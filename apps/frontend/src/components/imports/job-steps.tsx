"use client";

import { Check } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { WorkflowGates } from "@/lib/imports/plan";
import type { ImportJob } from "@/lib/imports/types";
import { importSteps } from "@/lib/imports/workflow";
import { cn } from "@/lib/cn";

export function JobSteps({ job, gates }: { job: ImportJob; gates: WorkflowGates }) {
  const pathname = usePathname();
  const steps = importSteps(job, gates, pathname);

  return (
    <nav aria-label="Import steps">
      <ol className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
        {steps.map((step, index) => {
          const href = step.href;
          const current = step.current;
          const done = step.done;
          return (
            <li key={step.id}>
              {href ? (
                <Link
                  href={href}
                  aria-current={current ? "step" : undefined}
                  className={cn(
                    "inline-flex items-center gap-2 rounded-lg px-3 py-2 text-body-sm no-underline",
                    current
                      ? "bg-accent text-accent-foreground"
                      : done
                        ? "border border-success-border bg-success-subtle text-foreground"
                        : "border border-border bg-card text-foreground hover:bg-muted",
                  )}
                >
                  <span className="text-caption">{index + 1}</span>
                  {step.label}
                  {done ? <Check className="size-3.5" aria-hidden="true" /> : null}
                  {done && !current ? <span className="text-caption">Done</span> : null}
                </Link>
              ) : (
                <span
                  aria-disabled="true"
                  className="inline-flex items-center gap-2 rounded-lg px-3 py-2 text-body-sm text-muted-foreground"
                >
                  <span className="text-caption">{index + 1}</span>
                  {step.label}
                  <span className="text-caption">Unavailable</span>
                </span>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
