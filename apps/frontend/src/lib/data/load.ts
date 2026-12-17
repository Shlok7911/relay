import { readRelayFailure } from "@/lib/api/errors";
import { readRelayConfig } from "@/lib/api/relay";
import { relayServiceHeaders } from "@/lib/api/upstream";
import {
  parseRelationshipGraph,
  parseRelationshipList,
  type GovernedRelationship,
  type RelationshipGraph,
} from "@/lib/data/relationships";
import {
  parseDatasetDetail,
  parseDatasetList,
  parseIssueList,
  parseRecordPage,
  parseSchema,
  type DatasetDetail,
  type DatasetIssue,
  type DatasetSchema,
  type DatasetSummary,
  type RecordPage,
} from "@/lib/data/parse";

export async function loadDatasets(): Promise<{ datasets: DatasetSummary[]; error: string | null }> {
  const response = await relayFetch("datasets");
  if (!response.ok) return { datasets: [], error: response.error };
  const datasets = parseDatasetList(response.body);
  if (!datasets) return { datasets: [], error: "The dataset list could not be read." };
  return { datasets, error: null };
}

export async function loadRelationshipBoard(): Promise<{
  relationships: GovernedRelationship[];
  graph: RelationshipGraph | null;
  error: string | null;
}> {
  const [listResponse, graphResponse] = await Promise.all([
    relayFetch("relationships"),
    relayFetch("relationships/graph"),
  ]);
  if (!listResponse.ok) return { relationships: [], graph: null, error: listResponse.error };
  const relationships = parseRelationshipList(listResponse.body);
  if (!relationships) return { relationships: [], graph: null, error: "The relationship catalog could not be read." };
  const graph = graphResponse.ok ? parseRelationshipGraph(graphResponse.body) : null;
  return { relationships, graph, error: null };
}

export async function loadDatasetExplorer(
  datasetId: string,
  versionId: string | null,
): Promise<{
  dataset: DatasetDetail | null;
  schema: DatasetSchema | null;
  issues: DatasetIssue[];
  preview: RecordPage | null;
  error: string | null;
}> {
  const versionQuery = versionId ? `?version_id=${encodeURIComponent(versionId)}` : "";
  const datasetResponse = await relayFetch(`datasets/${datasetId}`);
  if (!datasetResponse.ok) {
    return { dataset: null, schema: null, issues: [], preview: null, error: datasetResponse.error };
  }
  const dataset = parseDatasetDetail(datasetResponse.body);
  if (!dataset) {
    return { dataset: null, schema: null, issues: [], preview: null, error: "The dataset response was not recognised." };
  }
  const schemaResponse = await relayFetch(`datasets/${datasetId}/schema${versionQuery}`);
  if (!schemaResponse.ok) {
    return { dataset, schema: null, issues: [], preview: null, error: schemaResponse.error };
  }
  const schema = parseSchema(schemaResponse.body);
  if (!schema) {
    return { dataset, schema: null, issues: [], preview: null, error: "The schema response was not recognised." };
  }
  const issueResponse = await relayFetch(`datasets/${datasetId}/issues${versionQuery}`);
  if (!issueResponse.ok) {
    return { dataset, schema, issues: [], preview: null, error: issueResponse.error };
  }
  const issueList = parseIssueList(issueResponse.body);
  if (!issueList) {
    return { dataset, schema, issues: [], preview: null, error: "The validation issues could not be read." };
  }
  const table = schema.tables.find((item) => !item.is_empty) ?? schema.tables[0];
  if (!table) {
    return { dataset, schema, issues: issueList.issues, preview: null, error: null };
  }
  const previewResponse = await relayFetch(
    `datasets/${datasetId}/records${versionQuery}${versionQuery ? "&" : "?"}table_id=${table.id}&limit=50&offset=0`,
  );
  if (!previewResponse.ok) {
    return { dataset, schema, issues: issueList.issues, preview: null, error: previewResponse.error };
  }
  const preview = parseRecordPage(previewResponse.body);
  if (!preview) {
    return { dataset, schema, issues: issueList.issues, preview: null, error: "The record preview could not be read." };
  }
  return { dataset, schema, issues: issueList.issues, preview, error: null };
}

async function relayFetch(path: string): Promise<{ ok: true; body: unknown } | { ok: false; error: string }> {
  const config = await readRelayConfig();
  if (!config.ok) return { ok: false, error: config.message };
  let response: Response;
  try {
    response = await fetch(`${config.base}/api/v1/${path}`, {
      headers: relayServiceHeaders(config),
      cache: "no-store",
      signal: AbortSignal.timeout(20000),
    });
  } catch {
    return { ok: false, error: "The workspace service could not be reached." };
  }
  if (!response.ok) {
    const failure = await readRelayFailure(response);
    return { ok: false, error: failure.message };
  }
  try {
    return { ok: true, body: await response.json() };
  } catch {
    return { ok: false, error: "The workspace response could not be read." };
  }
}
