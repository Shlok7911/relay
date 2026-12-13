export type KnowledgeDocument = {
  id: string;
  filename: string;
  content_type: string;
  file_size: number;
  status: string;
  error_detail: string | null;
  chunk_count: number;
  created_at: string;
  updated_at: string;
};

export type KnowledgeChunk = {
  id: string;
  chunk_index: number;
  content: string;
  page: number | null;
  section: string | null;
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function parseDocument(value: unknown): KnowledgeDocument | null {
  if (!isRecord(value)) return null;
  if (!isUuid(value.id) || !isText(value.filename) || !isText(value.content_type)) return null;
  if (!isCount(value.file_size) || !isText(value.status) || !isCount(value.chunk_count)) return null;
  if (!isText(value.created_at) || !isText(value.updated_at)) return null;
  if (value.error_detail !== null && !isText(value.error_detail)) return null;
  return {
    id: value.id,
    filename: value.filename,
    content_type: value.content_type,
    file_size: value.file_size,
    status: value.status,
    error_detail: value.error_detail,
    chunk_count: value.chunk_count,
    created_at: value.created_at,
    updated_at: value.updated_at,
  };
}

export function parseDocumentList(value: unknown): KnowledgeDocument[] | null {
  if (!isRecord(value) || !Array.isArray(value.documents)) return null;
  const documents: KnowledgeDocument[] = [];
  for (const item of value.documents) {
    const document = parseDocument(item);
    if (!document) return null;
    documents.push(document);
  }
  return documents;
}

export function parseChunkList(value: unknown): { documentId: string; chunks: KnowledgeChunk[] } | null {
  if (!isRecord(value) || !isUuid(value.document_id) || !Array.isArray(value.chunks)) return null;
  const chunks: KnowledgeChunk[] = [];
  for (const item of value.chunks) {
    if (!isRecord(item) || !isUuid(item.id) || !isCount(item.chunk_index) || !isText(item.content)) return null;
    if (item.page !== null && !isCount(item.page)) return null;
    if (item.section !== null && !isText(item.section)) return null;
    chunks.push({
      id: item.id,
      chunk_index: item.chunk_index,
      content: item.content,
      page: item.page,
      section: item.section,
    });
  }
  return { documentId: value.document_id, chunks };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object";
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isUuid(value: unknown): value is string {
  return typeof value === "string" && UUID.test(value);
}

function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}
