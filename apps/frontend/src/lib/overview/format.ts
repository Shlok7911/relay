const COUNT_FORMAT = new Intl.NumberFormat("en");
const MONEY_FORMAT = new Intl.NumberFormat("en", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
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

export function formatMoney(value: number, currency: string | null = null): string {
  const amount = MONEY_FORMAT.format(value);
  return currency ? `${currency} ${amount}` : amount;
}

export function plural(count: number, singular: string, pluralForm = `${singular}s`): string {
  return `${formatCount(count)} ${count === 1 ? singular : pluralForm}`;
}

export function documentTypeLabel(contentType: string, filename: string): string {
  const lower = contentType.toLowerCase();
  if (lower.includes("pdf")) return "PDF";
  if (lower.includes("word") || lower.includes("docx") || filename.toLowerCase().endsWith(".docx")) {
    return "Word";
  }
  if (lower.includes("markdown") || filename.toLowerCase().endsWith(".md")) return "Markdown";
  if (lower.includes("text") || filename.toLowerCase().endsWith(".txt")) return "Text";
  if (lower.includes("html")) return "HTML";
  const ext = filename.includes(".") ? filename.slice(filename.lastIndexOf(".") + 1).toUpperCase() : "";
  return ext || "Document";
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
