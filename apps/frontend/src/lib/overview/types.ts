/** Figures the workspace API can return once an aggregate exists. */
export type RecordsMetric =
  | { status: "unavailable"; detail: string }
  | {
      status: "ready";
      value: number;
      /** Canonical entity types represented in the committed total, when known. */
      entityTypeCount: number | null;
      detail: string;
    };

export type CountMetric =
  | { status: "unavailable"; detail: string }
  | { status: "ready"; value: number; detail: string };

/** Warnings and errors stay separate. They are never added into one score. */
export type QualityMetric =
  | { status: "unavailable"; detail: string }
  | { status: "ready"; errors: number; warnings: number; detail: string };

export type DistributionItem = {
  entity: string;
  label: string;
  count: number;
};

export type DistributionState =
  | { status: "unavailable"; title: string; description: string }
  | { status: "ready"; items: DistributionItem[] };

export type RecentImportItem = {
  id: string;
  filename: string;
  status: string;
  createdAt: string;
  sheetCount: number | null;
  rowCount: number | null;
  warningCount: number | null;
  errorCount: number | null;
};

export type RecentImportsState =
  | { status: "empty"; title: string; description: string }
  | { status: "ready"; items: RecentImportItem[] };

export type AttentionItem = {
  id: string;
  severity: "warning" | "error";
  title: string;
  explanation: string;
  /** Only routes that already exist. Job-level pages are not implemented. */
  href: "/imports" | null;
};

export type AttentionState =
  | { status: "empty"; title: string; description: string }
  | { status: "ready"; items: AttentionItem[] };

export type OverviewWorkspace = {
  name: string;
  id: string | null;
  slug: string | null;
};

export type OverviewSnapshot = {
  workspace: OverviewWorkspace;
  records: RecordsMetric;
  importJobs: CountMetric;
  quality: QualityMetric;
  sources: CountMetric;
  distribution: DistributionState;
  recentImports: RecentImportsState;
  attention: AttentionState;
};

export type OverviewResult =
  | { ok: true; data: OverviewSnapshot }
  | { ok: false; message: string };
