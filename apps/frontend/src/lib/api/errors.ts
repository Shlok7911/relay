export type RelayFailure = {
  ok: false;
  status: number;
  code: string;
  message: string;
};

export function detailFromBody(body: unknown): { code: string; message: string } | null {
  if (!body || typeof body !== "object" || !("detail" in body)) return null;
  const detail = (body as { detail?: unknown }).detail;
  if (typeof detail === "string" && detail.trim()) {
    return { code: "request_failed", message: detail };
  }
  if (Array.isArray(detail)) {
    return { code: "invalid_request", message: "The request was not valid." };
  }
  if (!detail || typeof detail !== "object") return null;
  const record = detail as { code?: unknown; message?: unknown };
  const message = typeof record.message === "string" && record.message.trim() ? record.message : null;
  if (!message) return null;
  const code = typeof record.code === "string" && record.code.trim() ? record.code : "request_failed";
  return { code, message };
}

export async function readRelayFailure(response: Response): Promise<RelayFailure> {
  let code = "request_failed";
  let message = "The request could not be completed.";
  try {
    const body: unknown = await response.json();
    const parsed = detailFromBody(body);
    if (parsed) {
      code = parsed.code;
      message = parsed.message;
    }
  } catch {
    /* A non-JSON error still keeps the status code. */
  }
  return { ok: false, status: response.status, code, message };
}

export function networkFailure(error: unknown): RelayFailure {
  const timedOut = error instanceof Error && (error.name === "TimeoutError" || error.name === "AbortError");
  return {
    ok: false,
    status: 0,
    code: timedOut ? "timeout" : "network_error",
    message: timedOut
      ? "The workspace service took too long to respond."
      : "The workspace service could not be reached.",
  };
}
