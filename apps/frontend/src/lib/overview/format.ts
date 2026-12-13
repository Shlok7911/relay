const COUNT_FORMAT = new Intl.NumberFormat("en");
const TIMESTAMP_FORMAT = new Intl.DateTimeFormat("en", {
  dateStyle: "medium",
  timeStyle: "short",
});

const IMPORT_STATUS_LABELS: Record<string, string> = {
  received: "Received",
  needs_review: "Needs review",
  confirmed: "Confirmed",
  committing: "Committing",
  committed: "Committed",
  failed: "Failed",
};

export function formatCount(value: number): string {
  return COUNT_FORMAT.format(value);
}

export function plural(count: number, singular: string, pluralForm = `${singular}s`): string {
  return `${formatCount(count)} ${count === 1 ? singular : pluralForm}`;
}

export function formatTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return TIMESTAMP_FORMAT.format(date);
}

export function importStatusLabel(status: string): string {
  return IMPORT_STATUS_LABELS[status] ?? status.replaceAll("_", " ");
}

export function importStatusTone(status: string): "danger" | "warning" | "success" | "info" {
  if (status === "failed") return "danger";
  if (status === "needs_review") return "warning";
  if (status === "committed") return "success";
  return "info";
}
