/** Figures and sections for the company Overview dashboard. */

export type OverviewWorkspace = {
  name: string;
  id: string | null;
  slug: string | null;
};

export type KpiMetric =
  | { status: "unavailable"; detail: string }
  | { status: "not_configured"; detail: string }
  | {
      status: "ready";
      value: number;
      /** Pre-formatted primary figure for display. */
      display: string;
      detail: string;
      period?: string | null;
      unit?: string | null;
    }
  | {
      status: "multi_currency";
      currencies: string[];
      period: string;
      detail: string;
    };

export type InsightRow = {
  id: string;
  label: string;
  secondary?: string | null;
  value: string;
};

export type BusinessInsight =
  | { status: "unavailable"; title: string; description: string }
  | {
      status: "ready";
      id: string;
      title: string;
      description: string;
      period: string | null;
      currencyNote: string;
      rows: InsightRow[];
    };

export type KnowledgeDocType = {
  label: string;
  count: number;
};

export type RecentKnowledgeDoc = {
  id: string;
  filename: string;
  status: string;
  createdAt: string | null;
};

export type KnowledgeSnapshot =
  | { status: "unavailable"; title: string; description: string }
  | {
      status: "ready";
      indexedCount: number;
      totalCount: number;
      processingCount: number;
      failedCount: number;
      types: KnowledgeDocType[];
      recent: RecentKnowledgeDoc[];
    };

export type ConnectedDataset = {
  id: string;
  name: string;
  label: string;
  status: string;
  rowCount: number;
  uploadedAt: string | null;
};

export type ConnectedDataState =
  | { status: "unavailable"; title: string; description: string }
  | { status: "empty"; title: string; description: string }
  | {
      status: "ready";
      datasets: ConnectedDataset[];
      datasetCount: number;
      recordCount: number;
      relationshipCount: number | null;
    };

export type OverviewSnapshot = {
  workspace: OverviewWorkspace;
  /** Short description of what Relay helps this company understand. */
  tagline: string;
  workforce: KpiMetric;
  financial: KpiMetric;
  businessData: KpiMetric;
  knowledge: KpiMetric;
  insights: BusinessInsight[];
  knowledgeSnapshot: KnowledgeSnapshot;
  connectedData: ConnectedDataState;
};

export type OverviewResult =
  | { ok: true; data: OverviewSnapshot }
  | { ok: false; message: string };

/** @deprecated Legacy import-job shapes retained for unused panel modules. */
export type RecordsMetric =
  | { status: "unavailable"; detail: string }
  | {
      status: "ready";
      value: number;
      entityTypeCount: number | null;
      detail: string;
    };

export type CountMetric =
  | { status: "unavailable"; detail: string }
  | { status: "ready"; value: number; detail: string };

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
  href: "/imports" | null;
};

export type AttentionState =
  | { status: "empty"; title: string; description: string }
  | { status: "ready"; items: AttentionItem[] };
