import type { DriftItem, ImportCreated, RememberedImport } from "@/lib/imports/types";

const PREFIX = "relay-import-created:";
const snapshotCache = new Map<string, { raw: string | null; value: RememberedImport | null }>();

export function subscribeRememberedImport(onStoreChange: () => void): () => void {
  if (typeof window === "undefined") return () => undefined;
  const onChange = () => onStoreChange();
  window.addEventListener("storage", onChange);
  return () => window.removeEventListener("storage", onChange);
}

export function rememberedImportSnapshot(jobId: string): RememberedImport | null {
  if (typeof sessionStorage === "undefined") return null;
  const raw = sessionStorage.getItem(PREFIX + jobId);
  const cached = snapshotCache.get(jobId);
  if (cached && cached.raw === raw) return cached.value;
  let value: RememberedImport | null = null;
  if (raw) {
    try {
      value = parseRemembered(JSON.parse(raw), jobId);
    } catch {
      value = null;
    }
  }
  snapshotCache.set(jobId, { raw, value });
  return value;
}

export function rememberImportCreated(created: ImportCreated): void {
  if (typeof sessionStorage === "undefined") return;
  const remembered: RememberedImport = {
    jobId: created.job_id,
    explanations: Object.fromEntries(
      created.sheets.map((sheet) => [sheet.name, sheet.explanation.filter((line) => line.trim())]),
    ),
    drift: created.drift,
    fingerprintMatches: created.fingerprint_matches,
    savedMappingCount: created.saved_mappings.length,
  };
  try {
    const raw = JSON.stringify(remembered);
    sessionStorage.setItem(PREFIX + created.job_id, raw);
    snapshotCache.set(created.job_id, { raw, value: remembered });
  } catch {
    /* Inspection still loads from the job and sheet endpoints. */
  }
}

function parseRemembered(value: unknown, jobId: string): RememberedImport | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (record.jobId !== jobId) return null;
  const explanations: Record<string, string[]> = {};
  if (record.explanations && typeof record.explanations === "object") {
    for (const [name, lines] of Object.entries(record.explanations)) {
      if (Array.isArray(lines) && lines.every((line) => typeof line === "string")) {
        explanations[name] = lines;
      }
    }
  }
  const drift = Array.isArray(record.drift) ? record.drift.filter(isDriftItem) : [];
  const fingerprintMatches =
    record.fingerprintMatches === null || typeof record.fingerprintMatches === "boolean"
      ? record.fingerprintMatches
      : null;
  const savedMappingCount =
    typeof record.savedMappingCount === "number" && Number.isFinite(record.savedMappingCount)
      ? record.savedMappingCount
      : 0;
  return { jobId, explanations, drift, fingerprintMatches, savedMappingCount };
}

function isDriftItem(value: unknown): value is DriftItem {
  return Boolean(value && typeof value === "object" && typeof (value as { kind?: unknown }).kind === "string");
}
