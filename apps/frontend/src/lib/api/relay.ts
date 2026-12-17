import { connection } from "next/server";
import { type RelayFailure } from "@/lib/api/errors";
import { RELAY_WORKSPACE_ENABLED } from "@/lib/api/workspace-switch";

const WORKSPACE_ID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export type RelayConfig =
  | { ok: true; base: string; workspaceId: string; serviceToken: string }
  | {
      ok: false;
      code:
        | "workspace_not_configured"
        | "workspace_disabled"
        | "workspace_invalid"
        | "api_base_invalid"
        | "service_secret_not_configured";
      message: string;
    };

export async function readRelayConfig(): Promise<RelayConfig> {
  await connection();
  if (!RELAY_WORKSPACE_ENABLED) {
    return {
      ok: false,
      code: "workspace_disabled",
      message: "The configured workspace is turned off.",
    };
  }
  const workspaceId = process.env.RELAY_WORKSPACE_ID?.trim() ?? "";
  const serviceToken = process.env.RELAY_SERVICE_SECRET?.trim() ?? "";
  if (demoModeEnabled() && !serviceToken) {
    return {
      ok: false,
      code: "service_secret_not_configured",
      message: "The workspace service credential is not configured.",
    };
  }
  if (!workspaceId) {
    return {
      ok: false,
      code: "workspace_not_configured",
      message: "A workspace id is not configured for Relay.",
    };
  }
  if (!WORKSPACE_ID_PATTERN.test(workspaceId)) {
    return {
      ok: false,
      code: "workspace_invalid",
      message: "The workspace id is not a valid id.",
    };
  }
  const raw = process.env.RELAY_API_BASE?.trim() || "http://127.0.0.1:8000";
  try {
    const url = new URL(raw);
    if (url.protocol !== "http:" && url.protocol !== "https:") {
      return { ok: false, code: "api_base_invalid", message: "The workspace service address is not valid." };
    }
    return { ok: true, base: url.toString().replace(/\/$/, ""), workspaceId, serviceToken };
  } catch {
    return { ok: false, code: "api_base_invalid", message: "The workspace service address is not valid." };
  }
}

function demoModeEnabled(): boolean {
  const raw = process.env.RELAY_DEMO_MODE?.trim().toLowerCase() ?? "";
  return raw === "1" || raw === "true" || raw === "yes";
}

export function configFailure(config: Extract<RelayConfig, { ok: false }>): RelayFailure {
  return { ok: false, status: 503, code: config.code, message: config.message };
}
