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
