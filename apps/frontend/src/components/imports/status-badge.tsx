import { cn } from "@/lib/cn";
import { importStatusLabel, importStatusTone } from "@/lib/overview/format";

const TONE_CLASS = {
  danger: "border-danger-border bg-danger-background text-danger",
  warning: "border-warning-border bg-warning-background text-warning",
  success: "border-success-border bg-success-background text-success",
  info: "border-info-border bg-info-background text-info",
} as const;

export function StatusBadge({ status }: { status: string }) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-md border px-2 py-0.5 text-caption",
        TONE_CLASS[importStatusTone(status)],
      )}
    >
      {importStatusLabel(status)}
    </span>
  );
}
