import type { RelayFailure } from "@/lib/api/errors";

export function importFailurePresentation(failure: RelayFailure): { title: string; notFound: boolean } {
  if (isWorkspaceConfiguration(failure)) {
    return { title: "Workspace not configured", notFound: false };
  }
  if (isWorkspaceAuthorization(failure)) {
    return { title: "Workspace not authorized", notFound: false };
  }
  if (failure.code === "import_not_found" || failure.status === 404) {
    return { title: "Import not found", notFound: true };
  }
  return { title: "This import could not be loaded", notFound: false };
}

export function loadErrorTitle(failure: RelayFailure, fallback: string): string {
  const { title } = importFailurePresentation(failure);
  if (title === "This import could not be loaded") return fallback;
  return title;
}

function isWorkspaceConfiguration(failure: RelayFailure): boolean {
  return (
    failure.code === "workspace_not_configured" ||
    failure.code === "workspace_disabled" ||
    failure.code === "api_base_invalid" ||
    (failure.code === "workspace_invalid" && failure.status === 503)
  );
}

function isWorkspaceAuthorization(failure: RelayFailure): boolean {
  return (
    failure.code === "workspace_not_found" ||
    failure.code === "workspace_required" ||
    failure.code === "workspace_mismatch" ||
    failure.status === 401 ||
    failure.status === 403
  );
}
