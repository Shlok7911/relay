"use client";

import { useEffect, useId, useRef, useState, type RefObject } from "react";
import type { Citation } from "@/lib/assistant/answer";
import { citationLabel, documentDisplayTitle } from "@/lib/assistant/answer";
import {
  adjacentChunks,
  documentFormatLabel,
  loadDocumentClient,
} from "@/lib/knowledge/client-load";
import type { KnowledgeChunk, KnowledgeDocument } from "@/lib/knowledge/parse";

export type SelectedSource = {
  documentId: string;
  chunkId: string;
  excerpt: string;
  filename: string;
  page: number | null;
  section: string | null;
};

export function selectedSourceFromCitation(citation: Citation): SelectedSource {
  return {
    documentId: citation.document_id,
    chunkId: citation.chunk_id,
    excerpt: citation.excerpt,
    filename: citation.filename,
    page: citation.page,
    section: citation.section,
  };
}

export function SourceViewer({
  selection,
  onClose,
}: {
  selection: SelectedSource;
  onClose: () => void;
}) {
  const titleId = useId();
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <>
      <button
        type="button"
        aria-label="Close source viewer"
        className="fixed inset-0 z-overlay bg-dialog-overlay lg:hidden"
        onClick={onClose}
      />
      <aside
        role="complementary"
        aria-labelledby={titleId}
        className="fixed inset-0 z-drawer flex flex-col bg-surface lg:static lg:inset-auto lg:z-auto lg:h-full lg:max-h-full lg:w-[min(24rem,38%)] lg:shrink-0 lg:border-l lg:border-border"
      >
        <header className="flex items-start justify-between gap-3 border-b border-border px-4 py-3">
          <div className="min-w-0">
            <p className="text-caption text-muted-foreground">
              Source
              {selection.page !== null ? ` · page ${selection.page}` : ""}
              {selection.section ? ` · ${selection.section}` : ""}
            </p>
            <h2 id={titleId} className="mt-0.5 truncate text-h4 text-foreground">
              {documentDisplayTitle(selection.filename)}
            </h2>
            <p className="truncate text-caption text-muted-foreground">{selection.filename}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="shrink-0 rounded-lg border border-border bg-card px-2.5 py-1.5 text-body-sm text-foreground hover:bg-surface-secondary"
          >
            Close
          </button>
        </header>

        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
          <SourceViewerBody
            key={`${selection.documentId}:${selection.chunkId}:${reloadKey}`}
            selection={selection}
            onRetry={() => setReloadKey((value) => value + 1)}
          />
        </div>
      </aside>
    </>
  );
}

function SourceViewerBody({
  selection,
  onRetry,
}: {
  selection: SelectedSource;
  onRetry: () => void;
}) {
  const highlightRef = useRef<HTMLElement | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error" | "unavailable">("loading");
  const [error, setError] = useState<string | null>(null);
  const [document, setDocument] = useState<KnowledgeDocument | null>(null);
  const [chunks, setChunks] = useState<KnowledgeChunk[]>([]);

  useEffect(() => {
    let cancelled = false;
    void loadDocumentClient(selection.documentId).then((result) => {
      if (cancelled) return;
      if (!result.ok) {
        setError(result.error);
        setStatus(result.unavailable ? "unavailable" : "error");
        return;
      }
      setDocument(result.document);
      setChunks(result.chunks);
      setStatus("ready");
    });
    return () => {
      cancelled = true;
    };
  }, [selection.documentId]);

  useEffect(() => {
    if (status !== "ready") return;
    const node = highlightRef.current;
    if (!node) return;
    node.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [status, selection.chunkId, chunks]);

  const windowed = adjacentChunks(chunks, selection.chunkId, 1);
  const exactMatch =
    windowed.cited !== null &&
    (windowed.cited.content === selection.excerpt || windowed.cited.content.includes(selection.excerpt));

  if (status === "loading") {
    return (
      <p className="text-body text-muted-foreground" role="status">
        Loading source…
      </p>
    );
  }

  if (status === "unavailable") {
    return (
      <div role="status" className="rounded-lg border border-info-border bg-info-background px-3 py-3">
        <p className="text-body text-foreground">This document is no longer available in the workspace.</p>
        <CitationExcerpt selection={selection} />
      </div>
    );
  }

  if (status === "error") {
    return (
      <div role="alert" className="rounded-lg border border-danger-border bg-danger-subtle px-3 py-3">
        <p className="text-body text-foreground">{error ?? "The source could not be loaded."}</p>
        <button
          type="button"
          className="mt-3 rounded-lg border border-border bg-card px-3 py-1.5 text-body-sm text-foreground hover:bg-surface-secondary"
          onClick={onRetry}
        >
          Retry
        </button>
        <CitationExcerpt selection={selection} />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3">
      {document ? (
        <p className="text-caption text-muted-foreground">{documentFormatLabel(document.content_type)}</p>
      ) : null}
      {windowed.cited ? (
        <>
          <p className="text-caption text-muted-foreground">
            Showing the cited passage
            {exactMatch ? " with nearby context" : " from stored chunks"}.
          </p>
          {windowed.before.map((chunk) => (
            <ChunkBlock key={chunk.id} chunk={chunk} highlighted={false} />
          ))}
          <ChunkBlock
            chunk={windowed.cited}
            highlighted
            excerpt={selection.excerpt}
            highlightRef={highlightRef}
          />
          {windowed.after.map((chunk) => (
            <ChunkBlock key={chunk.id} chunk={chunk} highlighted={false} />
          ))}
        </>
      ) : (
        <>
          <p className="text-body-sm text-muted-foreground" role="status">
            The cited passage could not be located in the stored document. Showing the confirmed citation excerpt
            instead.
          </p>
          <CitationExcerpt selection={selection} highlightRef={highlightRef} />
        </>
      )}
    </div>
  );
}

function CitationExcerpt({
  selection,
  highlightRef,
}: {
  selection: SelectedSource;
  highlightRef?: RefObject<HTMLElement | null>;
}) {
  return (
    <figure
      ref={highlightRef}
      className="mt-3 scroll-mt-4 rounded-lg border border-primary bg-accent px-3 py-3"
    >
      <figcaption className="text-caption font-medium text-accent-foreground">Citation excerpt</figcaption>
      <p className="mt-2 whitespace-pre-wrap text-body-sm text-foreground">{selection.excerpt}</p>
      <p className="mt-2 text-caption text-muted-foreground">
        {citationLabel({
          marker: 0,
          document_id: selection.documentId,
          chunk_id: selection.chunkId,
          filename: selection.filename,
          page: selection.page,
          section: selection.section,
          chunk_index: 0,
          excerpt: selection.excerpt,
          similarity: 0,
        })}
      </p>
    </figure>
  );
}

function ChunkBlock({
  chunk,
  highlighted,
  excerpt,
  highlightRef,
}: {
  chunk: KnowledgeChunk;
  highlighted: boolean;
  excerpt?: string;
  highlightRef?: RefObject<HTMLElement | null>;
}) {
  const place = [
    `Passage ${chunk.chunk_index + 1}`,
    chunk.page !== null ? `page ${chunk.page}` : null,
    chunk.section,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <section
      ref={highlighted ? highlightRef : undefined}
      aria-current={highlighted ? "true" : undefined}
      className={
        highlighted
          ? "scroll-mt-4 rounded-lg border border-primary bg-accent px-3 py-3"
          : "rounded-lg border border-border bg-surface-secondary px-3 py-3"
      }
    >
      <p className={`text-caption ${highlighted ? "font-medium text-accent-foreground" : "text-muted-foreground"}`}>
        {highlighted ? "Cited passage · " : ""}
        {place}
      </p>
      <p className="mt-2 whitespace-pre-wrap text-body-sm text-foreground">
        {highlighted && excerpt && chunk.content === excerpt ? (
          <mark className="bg-transparent text-inherit">{chunk.content}</mark>
        ) : highlighted && excerpt && chunk.content.includes(excerpt) ? (
          <HighlightedContent content={chunk.content} excerpt={excerpt} />
        ) : (
          chunk.content
        )}
      </p>
    </section>
  );
}

function HighlightedContent({ content, excerpt }: { content: string; excerpt: string }) {
  const index = content.indexOf(excerpt);
  if (index < 0) return <>{content}</>;
  const before = content.slice(0, index);
  const after = content.slice(index + excerpt.length);
  return (
    <>
      {before}
      <mark className="rounded-sm bg-warning-subtle text-foreground">{excerpt}</mark>
      {after}
    </>
  );
}
