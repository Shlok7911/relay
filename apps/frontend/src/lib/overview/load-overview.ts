import type { OverviewResult, OverviewSnapshot, OverviewWorkspace } from "@/lib/overview/types";
import { readRelayConfig } from "@/lib/api/relay";
import { ACTIVE_WORKSPACE_NAME } from "@/lib/workspace";

/**
 * The live API can load one workspace by id. It cannot list import jobs,
 * sum committed records, or describe connected sources. Per-job issue,
 * preview, and commit routes need a job id this page cannot discover.
 * Sections that depend on those aggregates stay empty.
 */
export async function loadOverview(): Promise<OverviewResult> {
  const config = await readRelayConfig();
  if (!config.ok) {
    if (config.code === "workspace_not_configured" || config.code === "workspace_disabled") {
      return { ok: true, data: unavailableSnapshot(shellWorkspace()) };
    }
    return { ok: false, message: config.message };
  }

  let response: Response;
  try {
    response = await fetch(`${config.base}/api/v1/workspaces/${encodeURIComponent(config.workspaceId)}`, {
      headers: {
        Accept: "application/json",
        "X-Workspace-Id": config.workspaceId,
      },
      cache: "no-store",
      signal: AbortSignal.timeout(8000),
    });
  } catch (error) {
    const timedOut = error instanceof Error && (error.name === "TimeoutError" || error.name === "AbortError");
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
    data: unavailableSnapshot({
      name: body.name,
      id: body.id,
      slug: body.slug,
    }),
  };
}

function shellWorkspace(): OverviewWorkspace {
  return { name: ACTIVE_WORKSPACE_NAME, id: null, slug: null };
}

function unavailableSnapshot(workspace: OverviewWorkspace): OverviewSnapshot {
  return {
    workspace,
    records: {
      status: "unavailable",
      detail: "Committed record totals are not available.",
    },
    importJobs: {
      status: "unavailable",
      detail: "Import job totals are not available.",
    },
    quality: {
      status: "unavailable",
      detail: "Warning and error totals are not available.",
    },
    sources: {
      status: "unavailable",
      detail: "Connected sources are not available.",
    },
    distribution: {
      status: "unavailable",
      title: "No distribution to show",
      description: "Record counts by canonical entity are not available for this workspace.",
    },
    recentImports: {
      status: "empty",
      title: "No imports to show",
      description:
        "Recent files will appear here when import jobs can be listed, with status, time, and any warnings or errors.",
    },
    attention: {
      status: "empty",
      title: "Nothing needs attention",
      description:
        "Failed imports, validation errors, and unresolved mappings will be listed here. None are available for this workspace.",
    },
  };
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
