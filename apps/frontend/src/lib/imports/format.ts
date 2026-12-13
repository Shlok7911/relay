const BYTE_FORMAT = new Intl.NumberFormat("en", { maximumFractionDigits: 1 });
const RANK_FORMAT = new Intl.NumberFormat("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const DRIFT_LABELS: Record<string, string> = {
  sheet_added: "Sheet added",
  sheet_removed: "Sheet removed",
  classification_changed: "Classification changed",
  column_renamed: "Column renamed",
  column_removed: "Column removed",
  column_added: "Column added",
  type_changed: "Type changed",
};

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${BYTE_FORMAT.format(bytes / 1024)} KB`;
  return `${BYTE_FORMAT.format(bytes / (1024 * 1024))} MB`;
}

/** Classification rank is a review score, not a probability. */
export function formatReviewRank(rank: number): string {
  return RANK_FORMAT.format(rank);
}

export function entityLabel(entity: string | null): string {
  if (!entity) return "Unassigned";
  return entity
    .split("_")
    .map((part) => (part ? part.charAt(0).toUpperCase() + part.slice(1) : part))
    .join(" ");
}

export function driftLabel(kind: string): string {
  return DRIFT_LABELS[kind] ?? kind.replaceAll("_", " ");
}

export function countMapLabel(values: Record<string, number>): string {
  const entries = Object.entries(values);
  if (entries.length === 0) return "None";
  return entries.map(([key, count]) => `${key} (${count})`).join(", ");
}

export function reviewBandLabel(band: string): string | null {
  if (band === "high") return "High";
  if (band === "medium") return "Medium";
  if (band === "low") return "Low";
  return null;
}

export function dispositionLabel(disposition: string): string {
  if (disposition === "map") return "Map";
  if (disposition === "custom") return "Custom";
  if (disposition === "ignore") return "Ignore";
  return disposition;
}

export function originLabel(origin: string): string {
  if (origin === "profile") return "Saved profile";
  if (origin === "synonym") return "Synonym";
  if (origin === "llm") return "Language model";
  if (origin === "human") return "Manual";
  return origin;
}
