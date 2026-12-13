import { overviewPageClass } from "@/components/overview/overview-layout";

function Block({ className }: { className: string }) {
  return <div className={`rounded-md bg-muted ${className}`} />;
}

export function OverviewSkeleton() {
  return (
    <div className={overviewPageClass} aria-busy="true">
      <p className="sr-only">Loading overview</p>
      <div className="motion-safe:animate-pulse flex flex-col gap-8">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div className="flex flex-col gap-3">
            <Block className="h-4 w-24" />
            <Block className="h-8 w-40" />
            <Block className="h-4 w-64 max-w-full" />
            <Block className="h-8 w-36" />
          </div>
          <Block className="h-10 w-full sm:w-32" />
        </div>
        <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {["records", "jobs", "quality", "sources"].map((key) => (
            <li
              key={key}
              className="flex flex-col gap-3 rounded-xl border border-card-border bg-card p-5 shadow-sm"
            >
              <Block className="h-4 w-24" />
              <Block className="h-8 w-16" />
              <Block className="h-4 w-full" />
            </li>
          ))}
        </ul>
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {["distribution", "attention"].map((key) => (
            <div
              key={key}
              className="flex flex-col gap-4 rounded-xl border border-card-border bg-card p-5 shadow-sm"
            >
              <Block className="h-5 w-40" />
              <Block className="h-24 w-full" />
            </div>
          ))}
        </div>
        <div className="flex flex-col gap-4 rounded-xl border border-card-border bg-card p-5 shadow-sm">
          <Block className="h-5 w-36" />
          <Block className="h-20 w-full" />
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          {["import", "data", "assistant"].map((key) => (
            <Block key={key} className="h-16 w-full" />
          ))}
        </div>
      </div>
    </div>
  );
}
