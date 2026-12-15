import { formatDatasetLabel } from "@/lib/data/dataset-labels";

export type GovernedRelationship = {
  id: string;
  source_dataset_id: string;
  source_table_id: string;
  source_column_id: string;
  target_dataset_id: string;
  target_table_id: string;
  target_column_id: string;
  relationship_type: string;
  cardinality: string;
  discovery_method: string;
  confidence: string;
  validation_status: string;
  approval_status: string;
  fan_out_risk: string;
  safe_for_execution: boolean;
  explanation: string | null;
  evidence: Record<string, unknown>;
  block_reason: string | null;
  decision_actor: string | null;
  decision_at: string | null;
};

export type RelationshipGraph = {
  nodes: Array<{
    table_id: string;
    dataset_id: string;
    dataset_name: string;
    table_name: string;
    version_number: number;
  }>;
  edges: Array<{
    id: string;
    source_table_id: string;
    target_table_id: string;
    source_column: string;
    target_column: string;
    cardinality: string;
    approval_status: string;
  }>;
};

export type RelationshipAudienceFilter = "all" | "usable" | "needs_attention" | "not_usable";

export type RelationshipStatusTone = "success" | "warning" | "danger" | "muted" | "info";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

export function parseRelationshipList(value: unknown): GovernedRelationship[] | null {
  if (!isRecord(value) || !Array.isArray(value.relationships)) return null;
  const rows: GovernedRelationship[] = [];
  for (const item of value.relationships) {
    if (!isRecord(item) || typeof item.id !== "string") return null;
    rows.push({
      id: item.id,
      source_dataset_id: String(item.source_dataset_id ?? ""),
      source_table_id: String(item.source_table_id ?? ""),
      source_column_id: String(item.source_column_id ?? ""),
      target_dataset_id: String(item.target_dataset_id ?? ""),
      target_table_id: String(item.target_table_id ?? ""),
      target_column_id: String(item.target_column_id ?? ""),
      relationship_type: String(item.relationship_type ?? ""),
      cardinality: String(item.cardinality ?? ""),
      discovery_method: String(item.discovery_method ?? ""),
      confidence: String(item.confidence ?? ""),
      validation_status: String(item.validation_status ?? ""),
      approval_status: String(item.approval_status ?? ""),
      fan_out_risk: String(item.fan_out_risk ?? ""),
      safe_for_execution: item.safe_for_execution === true,
      explanation: typeof item.explanation === "string" ? item.explanation : null,
      evidence: isRecord(item.evidence) ? item.evidence : {},
      block_reason: typeof item.block_reason === "string" ? item.block_reason : null,
      decision_actor: typeof item.decision_actor === "string" ? item.decision_actor : null,
      decision_at: typeof item.decision_at === "string" ? item.decision_at : null,
    });
  }
  return rows;
}

export function queryUseLabel(row: GovernedRelationship): string {
  if (row.safe_for_execution) {
    return "Available to cross-dataset queries.";
  }
  return row.block_reason ?? "Not used by queries.";
}

export function parseRelationshipGraph(value: unknown): RelationshipGraph | null {
  if (!isRecord(value) || !Array.isArray(value.nodes) || !Array.isArray(value.edges)) return null;
  return {
    nodes: value.nodes.filter(isRecord).map((node) => ({
      table_id: String(node.table_id ?? ""),
      dataset_id: String(node.dataset_id ?? ""),
      dataset_name: String(node.dataset_name ?? ""),
      table_name: String(node.table_name ?? ""),
      version_number: Number(node.version_number ?? 0),
    })),
    edges: value.edges.filter(isRecord).map((edge) => ({
      id: String(edge.id ?? ""),
      source_table_id: String(edge.source_table_id ?? ""),
      target_table_id: String(edge.target_table_id ?? ""),
      source_column: String(edge.source_column ?? ""),
      target_column: String(edge.target_column ?? ""),
      cardinality: String(edge.cardinality ?? ""),
      approval_status: String(edge.approval_status ?? ""),
    })),
  };
}

function textEvidence(evidence: Record<string, unknown>, key: string): string | null {
  const value = evidence[key];
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

/** Business dataset name from relationship evidence, with a safe fallback. */
export function relationshipDatasetName(
  row: GovernedRelationship,
  side: "source" | "target",
): string {
  const key = side === "source" ? "source_dataset" : "target_dataset";
  const raw =
    textEvidence(row.evidence, key) ?? (side === "source" ? "Source dataset" : "Destination dataset");
  if (raw === "Source dataset" || raw === "Destination dataset") return raw;
  return formatDatasetLabel(raw);
}

/** Connecting field name from relationship evidence. */
export function relationshipFieldName(
  row: GovernedRelationship,
  side: "source" | "target",
): string {
  const key = side === "source" ? "source_column" : "target_column";
  return textEvidence(row.evidence, key) ?? (side === "source" ? "source field" : "destination field");
}

/** Short plain-language connection summary for cards and lists. */
export function relationshipConnectionSummary(row: GovernedRelationship): string {
  const sourceDataset = relationshipDatasetName(row, "source");
  const targetDataset = relationshipDatasetName(row, "target");
  const sourceField = relationshipFieldName(row, "source");
  const targetField = relationshipFieldName(row, "target");
  if (sourceField.toLowerCase() === targetField.toLowerCase()) {
    return `${sourceDataset} connects to ${targetDataset} through ${sourceField}.`;
  }
  return `${sourceDataset} (${sourceField}) connects to ${targetDataset} (${targetField}).`;
}

/** Human-readable explanation, falling back to the connection summary. */
export function relationshipPlainExplanation(row: GovernedRelationship): string {
  const explanation = row.explanation?.trim();
  if (explanation) return explanation;
  return relationshipConnectionSummary(row);
}

export function cardinalityPlainLabel(cardinality: string): string {
  switch (cardinality) {
    case "one_to_one":
      return "One record connects to one record";
    case "one_to_many":
      return "One record can connect to many records";
    case "many_to_one":
      return "Many records can connect to one record";
    case "many_to_many":
      return "Many records can connect to many records";
    default:
      return cardinality.replaceAll("_", " ") || "Connection pattern unknown";
  }
}

export function relationshipStatusLabel(row: GovernedRelationship): string {
  if (row.safe_for_execution) return "Approved and usable";
  if (row.approval_status === "rejected" || row.validation_status === "rejected") return "Rejected";
  if (row.validation_status === "stale") return "Needs revalidation";
  if (row.approval_status === "approved") return "Approved but not usable yet";
  if (row.validation_status === "high_confidence_candidate") return "Candidate — not approved";
  if (row.validation_status === "needs_review" || row.approval_status === "pending") {
    return "Needs review";
  }
  return "Not usable";
}

export function relationshipStatusTone(row: GovernedRelationship): RelationshipStatusTone {
  if (row.safe_for_execution) return "success";
  if (row.approval_status === "rejected" || row.validation_status === "rejected") return "danger";
  if (row.validation_status === "stale") return "muted";
  if (row.validation_status === "high_confidence_candidate") return "info";
  if (row.validation_status === "needs_review" || row.approval_status === "pending") return "warning";
  return "muted";
}

export function relationshipLimitation(row: GovernedRelationship): string | null {
  if (row.safe_for_execution) return null;
  if (row.block_reason?.trim()) return row.block_reason.trim();
  if (row.validation_status === "stale") {
    return "This connection is out of date and cannot be used until it is revalidated.";
  }
  if (row.fan_out_risk === "unsafe") {
    return "This connection has an unsafe fan-out risk and cannot be approved for queries.";
  }
  if (row.approval_status === "rejected") {
    return "This connection was rejected and is not available to queries.";
  }
  if (row.approval_status !== "approved") {
    return "Only approved connections can be used in cross-dataset answers.";
  }
  return queryUseLabel(row);
}

export function matchesAudienceFilter(
  row: GovernedRelationship,
  filter: RelationshipAudienceFilter,
): boolean {
  if (filter === "all") return true;
  if (filter === "usable") return row.safe_for_execution;
  if (filter === "not_usable") {
    return (
      !row.safe_for_execution &&
      (row.approval_status === "rejected" ||
        row.validation_status === "rejected" ||
        row.validation_status === "stale")
    );
  }
  return (
    !row.safe_for_execution &&
    row.approval_status !== "rejected" &&
    row.validation_status !== "rejected" &&
    row.validation_status !== "stale"
  );
}

export function canApproveRelationship(row: GovernedRelationship): boolean {
  return row.validation_status !== "stale" && row.fan_out_risk !== "unsafe";
}

export function evidenceWarnings(row: GovernedRelationship): string[] {
  const warnings = row.evidence.warnings;
  if (!Array.isArray(warnings)) return [];
  return warnings.map((item) => String(item)).filter((item) => item.trim().length > 0);
}
