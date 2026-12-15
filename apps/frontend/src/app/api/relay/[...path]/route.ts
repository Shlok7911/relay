import { connection } from "next/server";
import { configFailure, readRelayConfig } from "@/lib/api/relay";

const JOB = "[0-9a-fA-F-]{36}";

function allowed(method: string, parts: string[]): boolean {
  const path = parts.join("/");
  if (method === "POST" && path === "imports") return true;
  if (method === "GET" && new RegExp(`^imports/${JOB}$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^imports/${JOB}/sheets$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^imports/${JOB}/suggestions$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^imports/${JOB}/mapping-assist$`).test(path)) return true;
  if (method === "POST" && new RegExp(`^imports/${JOB}/mapping-assist$`).test(path)) return true;
  if (method === "PUT" && new RegExp(`^imports/${JOB}/mappings$`).test(path)) return true;
  if (method === "GET" && path === "mapping-profiles") return true;
  if (method === "POST" && path === "mapping-profiles") return true;
  if (method === "POST" && new RegExp(`^imports/${JOB}/mapping-profile$`).test(path)) return true;
  if (method === "POST" && new RegExp(`^imports/${JOB}/relationship-definitions/detect$`).test(path)) return true;
  if (method === "POST" && new RegExp(`^imports/${JOB}/relationship-definitions/validate$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^imports/${JOB}/relationship-definitions$`).test(path)) return true;
  if (method === "POST" && new RegExp(`^imports/${JOB}/relationship-definitions$`).test(path)) return true;
  if (method === "PATCH" && new RegExp(`^imports/${JOB}/relationship-definitions/${JOB}$`).test(path)) return true;
  if (method === "DELETE" && new RegExp(`^imports/${JOB}/relationship-definitions/${JOB}$`).test(path)) return true;
  if (method === "POST" && new RegExp(`^imports/${JOB}/relationships$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^imports/${JOB}/relationships$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^imports/${JOB}/preview$`).test(path)) return true;
  if (method === "POST" && new RegExp(`^imports/${JOB}/preview$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^imports/${JOB}/issues$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^imports/${JOB}/commit$`).test(path)) return true;
  if (method === "POST" && new RegExp(`^imports/${JOB}/commit$`).test(path)) return true;
  if (method === "GET" && path === "documents") return true;
  if (method === "POST" && path === "documents") return true;
  if (method === "GET" && new RegExp(`^documents/${JOB}$`).test(path)) return true;
  if (method === "DELETE" && new RegExp(`^documents/${JOB}$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^documents/${JOB}/chunks$`).test(path)) return true;
  if (method === "POST" && path === "assistant/questions") return true;
  if (method === "POST" && path === "assistant/query") return true;
  if (method === "GET" && path === "datasets") return true;
  if (method === "POST" && path === "datasets") return true;
  if (method === "GET" && path === "datasets/fx-coverage") return true;
  if (method === "PUT" && path === "datasets/fx-policy") return true;
  if (method === "GET" && path === "datasets/reporting-currency") return true;
  if (method === "PUT" && path === "datasets/reporting-currency") return true;
  if (method === "GET" && path === "datasets/headcount-source") return true;
  if (method === "PUT" && path === "datasets/headcount-source") return true;
  if (method === "GET" && path === "datasets/catalog") return true;
  if (method === "POST" && path === "datasets/query") return true;
  if (method === "GET" && path === "relationships") return true;
  if (method === "POST" && path === "relationships/discover") return true;
  if (method === "POST" && path === "relationships/revalidate") return true;
  if (method === "GET" && path === "relationships/graph") return true;
  if (method === "GET" && new RegExp(`^relationships/${JOB}$`).test(path)) return true;
  if (method === "POST" && new RegExp(`^relationships/${JOB}/approve$`).test(path)) return true;
  if (method === "POST" && new RegExp(`^relationships/${JOB}/reject$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^datasets/${JOB}$`).test(path)) return true;
  if (method === "DELETE" && new RegExp(`^datasets/${JOB}$`).test(path)) return true;
  if (method === "POST" && new RegExp(`^datasets/${JOB}/versions$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^datasets/${JOB}/tables$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^datasets/${JOB}/schema$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^datasets/${JOB}/profile$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^datasets/${JOB}/records$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^datasets/${JOB}/issues$`).test(path)) return true;
  if (method === "GET" && new RegExp(`^datasets/${JOB}/currency-metadata$`).test(path)) return true;
  if (method === "PUT" && new RegExp(`^datasets/${JOB}/currency-metadata$`).test(path)) return true;
  if (method === "PATCH" && new RegExp(`^datasets/${JOB}/columns/${JOB}$`).test(path)) return true;
  return false;
}

async function forward(request: Request, parts: string[]): Promise<Response> {
  if (!allowed(request.method, parts)) {
    return jsonError(404, "not_found", "This Relay route is not available.");
  }
  await connection();
  const config = await readRelayConfig();
  if (!config.ok) {
    const failure = configFailure(config);
    return jsonError(failure.status, failure.code, failure.message);
  }

  const headers = new Headers();
  headers.set("Accept", "application/json");
  headers.set("X-Workspace-Id", config.workspaceId);
  const contentType = request.headers.get("content-type");
  if (contentType && request.method !== "GET") headers.set("content-type", contentType);
  const length = request.headers.get("content-length");
  if (length && request.method !== "GET") headers.set("content-length", length);

  const init: RequestInit = {
    method: request.method,
    headers,
    body: request.method === "GET" ? undefined : request.body,
    cache: "no-store",
    signal: AbortSignal.timeout(120_000),
  };
  if (request.method !== "GET") {
    Object.assign(init, { duplex: "half" });
  }
  let upstream: Response;
  try {
    const requestUrl = new URL(request.url);
    upstream = await fetch(`${config.base}/api/v1/${parts.join("/")}${requestUrl.search}`, init);
  } catch {
    return jsonError(502, "network_error", "The workspace service could not be reached.");
  }

  const payload = await upstream.arrayBuffer();
  const responseType = upstream.headers.get("content-type") ?? "application/json";
  return new Response(payload, {
    status: upstream.status,
    headers: { "content-type": responseType },
  });
}

function jsonError(status: number, code: string, message: string): Response {
  return Response.json({ detail: { code, message } }, { status });
}

export async function GET(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  return forward(request, path);
}

export async function POST(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  return forward(request, path);
}

export async function PUT(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  return forward(request, path);
}

export async function PATCH(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  return forward(request, path);
}

export async function DELETE(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  return forward(request, path);
}
