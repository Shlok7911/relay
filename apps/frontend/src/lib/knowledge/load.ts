import { readRelayFailure } from "@/lib/api/errors";
import { readRelayConfig } from "@/lib/api/relay";
import { relayServiceHeaders } from "@/lib/api/upstream";
import { parseChunkList, parseDocument, parseDocumentList, type KnowledgeChunk, type KnowledgeDocument } from "@/lib/knowledge/parse";

export async function loadDocuments(): Promise<{ documents: KnowledgeDocument[]; error: string | null }> {
  const response = await relayFetch("documents");
  if (!response.ok) return { documents: [], error: response.error };
  const documents = parseDocumentList(response.body);
  if (!documents) return { documents: [], error: "The document list could not be read." };
  return { documents, error: null };
}

export async function loadDocument(
  documentId: string,
): Promise<{ document: KnowledgeDocument | null; chunks: KnowledgeChunk[]; error: string | null }> {
  const documentResponse = await relayFetch(`documents/${documentId}`);
  if (!documentResponse.ok) return { document: null, chunks: [], error: documentResponse.error };
  const document = parseDocument(documentResponse.body);
  if (!document) return { document: null, chunks: [], error: "The document response was not recognised." };
  const chunkResponse = await relayFetch(`documents/${documentId}/chunks`);
  if (!chunkResponse.ok) return { document, chunks: [], error: chunkResponse.error };
  const chunks = parseChunkList(chunkResponse.body);
  if (!chunks) return { document, chunks: [], error: "The document sections could not be read." };
  return { document, chunks: chunks.chunks, error: null };
}

async function relayFetch(path: string): Promise<{ ok: true; body: unknown } | { ok: false; error: string }> {
  const config = await readRelayConfig();
  if (!config.ok) return { ok: false, error: config.message };
  let response: Response;
  try {
    response = await fetch(`${config.base}/api/v1/${path}`, {
      headers: relayServiceHeaders(config),
      cache: "no-store",
      signal: AbortSignal.timeout(8000),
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
