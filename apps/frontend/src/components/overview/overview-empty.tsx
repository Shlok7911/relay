import type { LucideIcon } from "lucide-react";

export function OverviewEmpty({
  icon: Icon,
  title,
  description,
}: {
  icon: LucideIcon;
  title: string;
  description: string;
}) {
  return (
    <div className="flex flex-col items-start gap-3 rounded-lg border border-dashed border-border-strong bg-surface-sunken px-4 py-8">
      <span className="flex size-10 items-center justify-center rounded-lg bg-accent text-accent-foreground">
        <Icon className="size-5" aria-hidden="true" />
      </span>
      <div className="flex max-w-xl flex-col gap-1">
        <p className="text-body text-foreground">{title}</p>
        <p className="text-body-sm text-muted-foreground">{description}</p>
      </div>
    </div>
  );
}
