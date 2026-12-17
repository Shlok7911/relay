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
  version?: string | null;
  effective_date?: string | null;
};

export type SourceConflict = {
  summary: string;
  markers: number[];
};

export type RetrievalHit = {
  rank: number;
  chunk_id: string;
  document_id: string;
  filename: string;
  page: number | null;
  section: string | null;
  similarity: number;
  lexical_score: number;
  kept: boolean;
  excerpt: string;
  method?: string | null;
  rank_before?: number | null;
  rank_after?: number | null;
};

export type AssistantAnswer = {
  answer: string;
  insufficient_evidence: boolean;
  citations: Citation[];
  inferences: string[];
  sources_retrieved?: number | null;
  conflicts?: SourceConflict[];
  retrieval?: RetrievalHit[] | null;
  retrieval_ms?: number | null;
  retrieval_method?: string | null;
  reranked?: boolean | null;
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
  const conflicts = parseConflicts(record.conflicts);
  if (!conflicts) return null;
  const retrieval = parseRetrieval(record.retrieval);
  if (retrieval === undefined) return null;
  return {
    answer: record.answer,
    insufficient_evidence: record.insufficient_evidence,
    citations,
    inferences,
    sources_retrieved: parseCount(record.sources_retrieved),
    conflicts,
    retrieval,
    retrieval_ms: typeof record.retrieval_ms === "number" && Number.isFinite(record.retrieval_ms) ? record.retrieval_ms : null,
    retrieval_method: typeof record.retrieval_method === "string" && record.retrieval_method.trim() ? record.retrieval_method.trim() : null,
    reranked: typeof record.reranked === "boolean" ? record.reranked : null,
  };
}

const GENERIC_LIMITATION =
  /retrieved excerpts?|retrieved passages?|retrieved text|continuation beyond|stops before the passage|similarity score|evidence supplied|evidence was supplied|does not prove a policy|not evidence that a policy|cannot be treated as proof|no continuation|was not supplied|not in the retrieved/i;

export function visibleLimitations(items: string[]): string[] {
  const kept: string[] = [];
  for (const item of items) {
    const text = item.trim();
    if (!text || GENERIC_LIMITATION.test(text) || kept.includes(text)) continue;
    kept.push(text);
  }
  return kept;
}

export type AnswerBlock =
  | { kind: "paragraph"; text: string }
  | { kind: "heading"; text: string }
  | { kind: "list"; ordered: boolean; items: string[] };

export function answerBlocks(answer: string): AnswerBlock[] {
  const lines = answer.replace(/\r\n/g, "\n").split("\n");
  const blocks: AnswerBlock[] = [];
  let paragraph: string[] = [];
  let list: { ordered: boolean; items: string[] } | null = null;

  const flushParagraph = () => {
    const text = paragraph.join(" ").trim();
    if (text) blocks.push({ kind: "paragraph", text });
    paragraph = [];
  };
  const flushList = () => {
    if (list && list.items.length > 0) blocks.push({ kind: "list", ordered: list.ordered, items: [...list.items] });
    list = null;
  };

  for (const raw of lines) {
    const line = raw.trim();
    if (!line) {
      flushParagraph();
      flushList();
      continue;
    }
    const markdownHeading = /^#{1,3}\s+(.+)$/.exec(line);
    const boldHeading = /^\*\*(.+)\*\*$/.exec(line);
    if (markdownHeading || boldHeading) {
      flushParagraph();
      flushList();
      blocks.push({ kind: "heading", text: (markdownHeading?.[1] ?? boldHeading?.[1] ?? "").trim() });
      continue;
    }
    const bullet = /^[-*]\s+(.+)$/.exec(line);
    const numbered = /^\d+[.)]\s+(.+)$/.exec(line);
    if (bullet || numbered) {
      flushParagraph();
      const ordered = Boolean(numbered);
      const item = (bullet?.[1] ?? numbered?.[1] ?? "").trim();
      if (!list || list.ordered !== ordered) {
        flushList();
        list = { ordered, items: [] };
      }
      if (item) list.items.push(item);
      continue;
    }
    flushList();
    paragraph.push(line);
  }
  flushParagraph();
  flushList();
  if (blocks.length > 0) return blocks;
  const fallback = answer.trim();
  return fallback ? [{ kind: "paragraph", text: fallback }] : [];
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

export function isSubstantiveExcerpt(excerpt: string): boolean {
  const cleaned = excerpt
    .replace(/[#>*_`|]/g, " ")
    .replace(/[-:.]{2,}/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  const words = cleaned.match(/[A-Za-z]{2,}/g) ?? [];
  return words.length >= 3 || (words.length >= 2 && /\d/.test(cleaned));
}

export function citationLabel(citation: Citation): string {
  const parts = [citation.filename];
  if (citation.page !== null) parts.push(`page ${citation.page}`);
  if (citation.section) parts.push(citation.section);
  if (citation.version) parts.push(`version ${citation.version}`);
  if (citation.effective_date) parts.push(`effective ${citation.effective_date}`);
  return parts.join(", ");
}

/** Human-readable document title derived from the stored filename (no separate title field). */
export function documentDisplayTitle(filename: string): string {
  const base = filename.replace(/^.*[\\/]/, "").replace(/\.[^.]+$/, "").trim();
  if (!base) return filename.trim() || "Document";
  return base.replace(/_+/g, " ").replace(/\s+/g, " ").trim() || filename.trim();
}

/**
 * Stable inline labels keyed by chunk_id. Uses document titles, not marker numbers.
 * Distinguishes same-title documents and multiple passages from one document.
 * Identity for clicks remains document_id + chunk_id on the Citation object.
 */
export function inlineCitationLabels(citations: Citation[]): Map<string, string> {
  const labels = new Map<string, string>();
  const titleCounts = new Map<string, number>();
  for (const citation of citations) {
    const title = documentDisplayTitle(citation.filename).toLowerCase();
    titleCounts.set(title, (titleCounts.get(title) ?? 0) + 1);
  }
  const seenTitles = new Map<string, number>();
  for (const citation of citations) {
    const title = documentDisplayTitle(citation.filename);
    const key = title.toLowerCase();
    const total = titleCounts.get(key) ?? 1;
    const occurrence = (seenTitles.get(key) ?? 0) + 1;
    seenTitles.set(key, occurrence);
    if (total === 1) {
      labels.set(citation.chunk_id, title);
      continue;
    }
    const location =
      citation.page !== null
        ? `p. ${citation.page}`
        : citation.section
          ? citation.section
          : `passage ${citation.chunk_index + 1}`;
    labels.set(citation.chunk_id, `${title} · ${location}`);
  }
  return labels;
}

export function unansweredSuggestions(questions: string[], priorUserQuestions: string[]): string[] {
  const asked = new Set(priorUserQuestions.map(normalizeQuestion));
  return questions.filter((question) => {
    const normalized = normalizeQuestion(question);
    return normalized.length > 0 && !asked.has(normalized);
  });
}

function normalizeQuestion(value: string): string {
  return value.trim().toLowerCase().replace(/\s+/g, " ");
}

export function sourceCountLabel(count: number): string {
  return `${count} ${count === 1 ? "source" : "sources"} retrieved`;
}

export function parseCitation(value: unknown): Citation | null {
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
    version: typeof record.version === "string" && record.version.trim() ? record.version.trim() : null,
    effective_date: typeof record.effective_date === "string" && record.effective_date.trim() ? record.effective_date.trim() : null,
  };
}

function parseConflicts(value: unknown): SourceConflict[] | null {
  if (value === undefined) return [];
  if (!Array.isArray(value)) return null;
  const conflicts: SourceConflict[] = [];
  for (const item of value) {
    if (!item || typeof item !== "object") return null;
    const record = item as Record<string, unknown>;
    if (typeof record.summary !== "string" || !record.summary.trim() || !Array.isArray(record.markers)) return null;
    const markers = record.markers.filter((marker) => isCount(marker) && marker > 0);
    if (markers.length !== record.markers.length || markers.length < 2) return null;
    conflicts.push({ summary: record.summary.trim(), markers });
  }
  return conflicts;
}

function parseRetrieval(value: unknown): RetrievalHit[] | null | undefined {
  if (value === undefined || value === null) return null;
  if (!Array.isArray(value)) return undefined;
  const hits: RetrievalHit[] = [];
  for (const item of value) {
    const hit = parseRetrievalHit(item);
    if (!hit) return undefined;
    hits.push(hit);
  }
  return hits;
}

function parseRetrievalHit(value: unknown): RetrievalHit | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (!isUuid(record.document_id) || !isUuid(record.chunk_id)) return null;
  if (typeof record.filename !== "string" || !record.filename.trim()) return null;
  if (typeof record.excerpt !== "string" || !record.excerpt.trim()) return null;
  if (!isCount(record.rank) || record.rank < 1) return null;
  if (record.page !== null && !isCount(record.page)) return null;
  if (record.section !== null && typeof record.section !== "string") return null;
  if (typeof record.similarity !== "number" || Number.isNaN(record.similarity)) return null;
  if (typeof record.lexical_score !== "number" || Number.isNaN(record.lexical_score)) return null;
  if (typeof record.kept !== "boolean") return null;
  return {
    rank: record.rank,
    chunk_id: record.chunk_id,
    document_id: record.document_id,
    filename: record.filename,
    page: record.page,
    section: typeof record.section === "string" && record.section.trim() ? record.section : null,
    similarity: record.similarity,
    lexical_score: record.lexical_score,
    kept: record.kept,
    excerpt: record.excerpt,
    method: typeof record.method === "string" && record.method.trim() ? record.method.trim() : null,
    rank_before: isCount(record.rank_before) && record.rank_before > 0 ? record.rank_before : null,
    rank_after: isCount(record.rank_after) && record.rank_after > 0 ? record.rank_after : null,
  };
}

function parseCount(value: unknown): number | null {
  return isCount(value) ? value : null;
}

function isUuid(value: unknown): value is string {
  return typeof value === "string" && UUID.test(value);
}

function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}
