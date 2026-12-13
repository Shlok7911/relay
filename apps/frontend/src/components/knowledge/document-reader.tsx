import Link from "next/link";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import type { KnowledgeChunk, KnowledgeDocument } from "@/lib/knowledge/parse";
import { formatTimestamp } from "@/lib/overview/format";

export function DocumentReader({
  document,
  chunks,
  error,
}: {
  document: KnowledgeDocument | null;
  chunks: KnowledgeChunk[];
  error: string | null;
}) {
  if (error || !document) {
    return (
      <div className="mx-auto flex w-full max-w-3xl flex-col gap-4">
        <p role="alert" className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
          {error ?? "Document does not exist."}
        </p>
        <Link href="/knowledge" className={secondaryActionClass}>
          Back to documents
        </Link>
      </div>
    );
  }

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-6">
      <div className="flex flex-col gap-3">
        <Link href="/knowledge" className="text-body-sm text-link no-underline hover:underline">
          Knowledge
        </Link>
        <h1 className="text-h1 text-foreground">{document.filename}</h1>
        <p className="text-body text-muted-foreground">Uploaded {formatTimestamp(document.created_at)}</p>
        {document.error_detail ? (
          <p role="alert" className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
            {document.error_detail}
          </p>
        ) : null}
      </div>
      {chunks.length === 0 ? (
        <p className="text-body text-muted-foreground">This document has no stored passages.</p>
      ) : (
        <ol className="flex flex-col gap-4">
          {chunks.map((chunk) => (
            <li
              key={chunk.id}
              id={`chunk-${chunk.id}`}
              className="scroll-mt-24 rounded-xl border border-card-border bg-card px-5 py-4 shadow-sm target:border-primary"
            >
              <p className="text-caption text-muted-foreground">
                Passage {chunk.chunk_index + 1}
                {chunk.page !== null ? ` · page ${chunk.page}` : ""}
                {chunk.section ? ` · ${chunk.section}` : ""}
              </p>
              <p className="mt-2 whitespace-pre-wrap text-body text-foreground">{chunk.content}</p>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
