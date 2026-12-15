import { readRelayFailure } from "@/lib/api/errors";
import { parseChunkList, parseDocument, type KnowledgeChunk, type KnowledgeDocument } from "@/lib/knowledge/parse";

export type ClientDocumentLoad =
  | { ok: true; document: KnowledgeDocument; chunks: KnowledgeChunk[] }
  | { ok: false; error: string; unavailable: boolean };

export async function loadDocumentClient(
  documentId: string,
  fetchImpl: typeof fetch = fetch,
): Promise<ClientDocumentLoad> {
  const documentResponse = await relayGet(`documents/${documentId}`, fetchImpl);
  if (!documentResponse.ok) {
    return {
      ok: false,
      error: documentResponse.error,
      unavailable: documentResponse.status === 404,
    };
  }
  const document = parseDocument(documentResponse.body);
  if (!document) {
    return { ok: false, error: "The document response was not recognised.", unavailable: false };
  }
  const chunkResponse = await relayGet(`documents/${documentId}/chunks`, fetchImpl);
  if (!chunkResponse.ok) {
    return {
      ok: false,
      error: chunkResponse.error,
      unavailable: chunkResponse.status === 404,
    };
  }
  const chunks = parseChunkList(chunkResponse.body);
  if (!chunks) {
    return { ok: false, error: "The document sections could not be read.", unavailable: false };
  }
  return { document, chunks: chunks.chunks, ok: true };
}

export function documentFormatLabel(contentType: string): string {
  const value = contentType.toLowerCase();
  if (value.includes("pdf")) return "PDF";
  if (value.includes("wordprocessingml") || value.includes("msword") || value.endsWith("docx")) return "DOCX";
  if (value.includes("markdown")) return "Markdown";
  if (value.startsWith("text/plain") || value === "text/txt") return "Text";
  return contentType;
}

export function adjacentChunks(
  chunks: KnowledgeChunk[],
  chunkId: string,
  radius = 1,
): { before: KnowledgeChunk[]; cited: KnowledgeChunk | null; after: KnowledgeChunk[] } {
  const index = chunks.findIndex((chunk) => chunk.id === chunkId);
  if (index < 0) return { before: [], cited: null, after: [] };
  const cited = chunks[index] ?? null;
  const before = chunks.slice(Math.max(0, index - radius), index);
  const after = chunks.slice(index + 1, index + 1 + radius);
  return { before, cited, after };
}

async function relayGet(
  path: string,
  fetchImpl: typeof fetch,
): Promise<{ ok: true; body: unknown } | { ok: false; error: string; status: number }> {
  let response: Response;
  try {
    response = await fetchImpl(`/api/relay/${path}`, {
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
  } catch {
    return { ok: false, error: "The workspace service could not be reached.", status: 0 };
  }
  if (!response.ok) {
    const failure = await readRelayFailure(response);
    return { ok: false, error: failure.message, status: response.status };
  }
  try {
    return { ok: true, body: await response.json() };
  } catch {
    return { ok: false, error: "The workspace response could not be read.", status: response.status };
  }
}
