/**
 * Headers for a server-side call to FastAPI.
 * Browser-supplied workspace and credential headers are dropped.
 * The service token is attached only when the server config has one.
 */

const DROPPED = new Set([
  "authorization",
  "cookie",
  "proxy-authorization",
  "x-relay-service-token",
  "x-workspace-id",
]);

export const RELAY_SERVICE_HEADER = "X-Relay-Service-Token";

export function relayServiceHeaders(
  config: { workspaceId: string; serviceToken: string },
  extra?: HeadersInit,
): Headers {
  const headers = new Headers();
  if (extra) {
    new Headers(extra).forEach((value, key) => {
      if (!DROPPED.has(key.toLowerCase())) headers.set(key, value);
    });
  }
  if (!headers.has("accept")) headers.set("Accept", "application/json");
  headers.set("X-Workspace-Id", config.workspaceId);
  if (config.serviceToken) headers.set(RELAY_SERVICE_HEADER, config.serviceToken);
  return headers;
}
