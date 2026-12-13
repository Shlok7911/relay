export type Citation = {
  marker: number;
  document_id: string;
  chunk_id: string;
  filename: string;
  page: number | null;
  section: string | null;
  chunk_index: number;
  excerpt: string;
  similarity: number;
};

export type AssistantAnswer = {
  answer: string;
  insufficient_evidence: boolean;
  citations: Citation[];
  inferences: string[];
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function parseAnswer(value: unknown): AssistantAnswer | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (typeof record.answer !== "string" || !record.answer.trim()) return null;
  if (typeof record.insufficient_evidence !== "boolean" || !Array.isArray(record.citations)) return null;
  if (!Array.isArray(record.inferences)) return null;
  const inferences = record.inferences.flatMap((item) =>
    typeof item === "string" && item.trim() ? [item.trim()] : [],
  );
  if (inferences.length !== record.inferences.filter((item) => typeof item === "string").length) return null;
  const citations: Citation[] = [];
  for (const item of record.citations) {
    const citation = parseCitation(item);
    if (!citation) return null;
    citations.push(citation);
  }
  return {
    answer: record.answer,
    insufficient_evidence: record.insufficient_evidence,
    citations,
    inferences,
  };
}

export type AnswerSegment = { kind: "text"; text: string } | { kind: "citation"; marker: number };

export function answerSegments(answer: string): AnswerSegment[] {
  return answer
    .split(/(\[\d+\])/g)
    .filter((part) => part.length > 0)
    .map((part) => {
      const match = /^\[(\d+)\]$/.exec(part);
      if (!match) return { kind: "text", text: part };
      return { kind: "citation", marker: Number(match[1]) };
    });
}

export function citationLabel(citation: Citation): string {
  const parts = [citation.filename];
  if (citation.page !== null) parts.push(`page ${citation.page}`);
  if (citation.section) parts.push(citation.section);
  return parts.join(", ");
}

function parseCitation(value: unknown): Citation | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (!isUuid(record.document_id) || !isUuid(record.chunk_id)) return null;
  if (typeof record.filename !== "string" || !record.filename.trim()) return null;
  if (typeof record.excerpt !== "string" || !record.excerpt.trim()) return null;
  if (!isCount(record.marker) || !isCount(record.chunk_index)) return null;
  if (record.page !== null && !isCount(record.page)) return null;
  if (record.section !== null && typeof record.section !== "string") return null;
  if (typeof record.similarity !== "number" || Number.isNaN(record.similarity)) return null;
  return {
    marker: record.marker,
    document_id: record.document_id,
    chunk_id: record.chunk_id,
    filename: record.filename,
    page: record.page,
    section: typeof record.section === "string" && record.section.trim() ? record.section : null,
    chunk_index: record.chunk_index,
    excerpt: record.excerpt,
    similarity: record.similarity,
  };
}

function isUuid(value: unknown): value is string {
  return typeof value === "string" && UUID.test(value);
}

function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}
