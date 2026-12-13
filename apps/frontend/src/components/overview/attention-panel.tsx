import { ArrowRight, CircleCheck, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { OverviewEmpty } from "@/components/overview/overview-empty";
import { OverviewPanel } from "@/components/overview/overview-panel";
import { cn } from "@/lib/cn";
import type { AttentionItem, AttentionState } from "@/lib/overview/types";

export function AttentionPanel({ state }: { state: AttentionState }) {
  return (
    <OverviewPanel
      id="needs-attention"
      title="Needs attention"
      description="Failed imports, validation errors, and unresolved mappings."
    >
      {state.status === "empty" ? (
        <OverviewEmpty icon={CircleCheck} title={state.title} description={state.description} />
      ) : (
        <ul className="flex flex-col gap-3">
          {state.items.map((item) => (
            <li key={item.id}>
              <AttentionRow item={item} />
            </li>
          ))}
        </ul>
      )}
    </OverviewPanel>
  );
}

function AttentionRow({ item }: { item: AttentionItem }) {
  const error = item.severity === "error";
  return (
    <article
      className={cn(
        "flex gap-3 rounded-lg border px-4 py-3",
        error ? "border-danger-border bg-danger-subtle" : "border-warning-border bg-warning-subtle",
      )}
    >
      <TriangleAlert
        className={cn("mt-0.5 size-4 shrink-0", error ? "text-danger" : "text-warning")}
        aria-hidden="true"
      />
      <div className="min-w-0 flex-1">
        <h3 className="text-body text-foreground">{item.title}</h3>
        <p className="mt-1 text-body-sm text-muted-foreground">{item.explanation}</p>
        {item.href ? (
          <Link
            href={item.href}
            className="mt-2 inline-flex items-center gap-1 text-body-sm text-link no-underline hover:underline"
          >
            View imports
            <ArrowRight className="size-4" aria-hidden="true" />
          </Link>
        ) : null}
      </div>
    </article>
  );
}
