import { readRelayFailure } from "@/lib/api/errors";
import { readRelayConfig } from "@/lib/api/relay";
import {
  parseStructuredQueryResponse,
  type StructuredQueryResult,
} from "@/lib/assistant/structured";
import {
  parseDatasetList,
  parseHeadcountSource,
  parseReportingCurrency,
} from "@/lib/data/parse";
import { parseRelationshipList } from "@/lib/data/relationships";
import { parseDocumentList } from "@/lib/knowledge/parse";
import {
  buildOverviewSnapshot,
  EMPLOYEE_COUNT_QUESTION,
  EXPENDITURE_BY_QUARTER_QUESTION,
} from "@/lib/overview/build-snapshot";
import type { OverviewResult, OverviewWorkspace } from "@/lib/overview/types";
import { ACTIVE_WORKSPACE_NAME } from "@/lib/workspace";

/**
 * Overview composes existing workspace, dataset, document, governance, and
 * structured-query APIs. Partial section failures stay on the page as
 * unavailable states instead of failing the whole dashboard.
 */
export async function loadOverview(): Promise<OverviewResult> {
  const config = await readRelayConfig();
  if (!config.ok) {
    if (config.code === "workspace_not_configured" || config.code === "workspace_disabled") {
      return {
        ok: true,
        data: buildOverviewSnapshot({
          workspace: shellWorkspace(),
          datasets: null,
          documents: null,
          headcount: null,
          reportingCurrency: null,
          relationshipCount: null,
          expenditureQuery: null,
          employeeQuery: null,
          datasetsError: config.message,
          documentsError: config.message,
        }),
      };
    }
    return { ok: false, message: config.message };
  }

  const workspaceResult = await fetchWorkspace(config.base, config.workspaceId);
  if (!workspaceResult.ok) {
    return { ok: false, message: workspaceResult.message };
  }

  const [datasetsResult, documentsResult, headcountResult, currencyResult, relationshipsResult] =
    await Promise.all([
      fetchJson(config.base, config.workspaceId, "datasets"),
      fetchJson(config.base, config.workspaceId, "documents"),
      fetchJson(config.base, config.workspaceId, "datasets/headcount-source"),
      fetchJson(config.base, config.workspaceId, "datasets/reporting-currency"),
      fetchJson(config.base, config.workspaceId, "relationships"),
    ]);

  const datasets = datasetsResult.ok ? parseDatasetList(datasetsResult.body) : null;
  const documents = documentsResult.ok ? parseDocumentList(documentsResult.body) : null;
  const headcount = headcountResult.ok ? parseHeadcountSource(headcountResult.body) : null;
  const reportingCurrency = currencyResult.ok
    ? parseReportingCurrency(currencyResult.body)
    : null;
  const relationships = relationshipsResult.ok
    ? parseRelationshipList(relationshipsResult.body)
    : null;

  const runEmployeeQuery = headcount?.status === "configured";
  const [expenditureQuery, employeeQuery] = await Promise.all([
    runStructuredQuery(config.base, config.workspaceId, EXPENDITURE_BY_QUARTER_QUESTION),
    runEmployeeQuery
      ? runStructuredQuery(config.base, config.workspaceId, EMPLOYEE_COUNT_QUESTION)
      : Promise.resolve(null),
  ]);

  return {
    ok: true,
    data: buildOverviewSnapshot({
      workspace: workspaceResult.workspace,
      datasets,
      documents,
      headcount,
      reportingCurrency,
      relationshipCount: relationships ? relationships.length : null,
      expenditureQuery,
      employeeQuery,
      datasetsError: datasetsResult.ok
        ? datasets
          ? null
          : "The dataset list could not be read."
        : datasetsResult.error,
      documentsError: documentsResult.ok
        ? documents
          ? null
          : "The document list could not be read."
        : documentsResult.error,
    }),
  };
}

function shellWorkspace(): OverviewWorkspace {
  return { name: ACTIVE_WORKSPACE_NAME, id: null, slug: null };
}

async function fetchWorkspace(
  base: string,
  workspaceId: string,
): Promise<{ ok: true; workspace: OverviewWorkspace } | { ok: false; message: string }> {
  let response: Response;
  try {
    response = await fetch(`${base}/api/v1/workspaces/${encodeURIComponent(workspaceId)}`, {
      headers: {
        Accept: "application/json",
        "X-Workspace-Id": workspaceId,
      },
      cache: "no-store",
      signal: AbortSignal.timeout(8000),
    });
  } catch (error) {
    const timedOut =
      error instanceof Error && (error.name === "TimeoutError" || error.name === "AbortError");
    return {
      ok: false,
      message: timedOut
        ? "The workspace service took too long to respond."
        : "The workspace service could not be reached.",
    };
  }

  if (!response.ok) {
    return { ok: false, message: await workspaceErrorMessage(response) };
  }

  let body: unknown;
  try {
    body = await response.json();
  } catch {
    return { ok: false, message: "The workspace response could not be read." };
  }
  if (!isWorkspaceView(body)) {
    return { ok: false, message: "The workspace response was not recognised." };
  }

  return {
    ok: true,
    workspace: { name: body.name, id: body.id, slug: body.slug },
  };
}

async function fetchJson(
  base: string,
  workspaceId: string,
  path: string,
): Promise<{ ok: true; body: unknown } | { ok: false; error: string }> {
  let response: Response;
  try {
    response = await fetch(`${base}/api/v1/${path}`, {
      headers: {
        Accept: "application/json",
        "X-Workspace-Id": workspaceId,
      },
      cache: "no-store",
      signal: AbortSignal.timeout(12000),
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

async function runStructuredQuery(
  base: string,
  workspaceId: string,
  question: string,
): Promise<StructuredQueryResult | null> {
  let response: Response;
  try {
    response = await fetch(`${base}/api/v1/datasets/query`, {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-Workspace-Id": workspaceId,
      },
      body: JSON.stringify({ question }),
      cache: "no-store",
      signal: AbortSignal.timeout(25000),
    });
  } catch {
    return null;
  }
  if (!response.ok) return null;
  try {
    return parseStructuredQueryResponse(await response.json());
  } catch {
    return null;
  }
}

function isWorkspaceView(value: unknown): value is { id: string; name: string; slug: string } {
  if (!value || typeof value !== "object") return false;
  const record = value as Record<string, unknown>;
  return (
    typeof record.id === "string" &&
    typeof record.name === "string" &&
    record.name.trim().length > 0 &&
    typeof record.slug === "string"
  );
}

async function workspaceErrorMessage(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (body && typeof body === "object" && "detail" in body) {
      const detail = (body as { detail?: unknown }).detail;
      if (detail && typeof detail === "object" && "message" in detail) {
        const message = (detail as { message?: unknown }).message;
        if (typeof message === "string" && message.trim()) return message;
      }
    }
  } catch {
    /* The status is enough to choose the fallback copy. */
  }
  return "The workspace could not be loaded.";
}
