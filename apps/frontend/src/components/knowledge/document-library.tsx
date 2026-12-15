"use client";

import { FileText, Upload, X } from "lucide-react";
import Link from "next/link";
import { useCallback, useId, useState } from "react";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import { readRelayFailure } from "@/lib/api/errors";
import { formatBytes } from "@/lib/imports/format";
import { parseDocument, parseDocumentList, type KnowledgeDocument } from "@/lib/knowledge/parse";
import { validateKnowledgeFile } from "@/lib/knowledge/validate-document";
import { formatTimestamp } from "@/lib/overview/format";
import { cn } from "@/lib/cn";

const TONE = {
  ready: "border-success-border bg-success-background text-success",
  processing: "border-info-border bg-info-background text-info",
  failed: "border-danger-border bg-danger-background text-danger",
} as const;

export function DocumentLibrary({
  initialDocuments,
  initialError,
}: {
  initialDocuments: KnowledgeDocument[];
  initialError: string | null;
}) {
  const inputId = useId();
  const [documents, setDocuments] = useState(initialDocuments);
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState(initialError);
  const [dragOver, setDragOver] = useState(false);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    const response = await fetch("/api/relay/documents", { cache: "no-store" });
    if (!response.ok) {
      const failure = await readRelayFailure(response);
      setError(failure.message);
      setDocuments([]);
      return;
    }
    const parsed = parseDocumentList(await response.json());
    if (!parsed) {
      setError("The document list could not be read.");
      setDocuments([]);
      return;
    }
    setError(null);
    setDocuments(parsed);
  }, []);

  function choose(next: File | null) {
    if (!next) {
      setFile(null);
      return;
    }
    const problem = validateKnowledgeFile(next);
    setFile(problem ? null : next);
    setError(problem);
  }

  async function upload() {
    if (!file || busy) return;
    const problem = validateKnowledgeFile(file);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    const body = new FormData();
    body.append("file", file, file.name);
    try {
      const response = await fetch("/api/relay/documents", { method: "POST", body });
      if (!response.ok) {
        const failure = await readRelayFailure(response);
        setError(failure.message);
        return;
      }
      const created = parseDocument(await response.json());
      if (!created) {
        setError("The upload response was not recognised.");
        return;
      }
      if (created.status === "failed" && created.error_detail) setError(created.error_detail);
      setFile(null);
      await refresh();
    } catch {
      setError("The workspace service could not be reached.");
    } finally {
      setBusy(false);
    }
  }

  async function remove(document: KnowledgeDocument) {
    if (!window.confirm(`Delete ${document.filename}?`)) return;
    setError(null);
    const response = await fetch(`/api/relay/documents/${document.id}`, { method: "DELETE" });
    if (!response.ok && response.status !== 204) {
      const failure = await readRelayFailure(response);
      setError(failure.message);
      return;
    }
    await refresh();
  }

  return (
    <div className="flex flex-col gap-8">
      {error ? (
        <p role="alert" className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
          {error}
        </p>
      ) : null}
      <section aria-labelledby="upload-document" className="flex flex-col gap-4">
        <h2 id="upload-document" className="text-h4 text-foreground">
          Upload
        </h2>
        <div
          className={cn(
            "flex flex-col items-center gap-3 rounded-xl border border-dashed border-border-strong bg-surface-sunken px-6 py-10 text-center",
            dragOver && "border-primary bg-accent",
          )}
          onDragEnter={(event) => {
            event.preventDefault();
            setDragOver(true);
          }}
          onDragOver={(event) => {
            event.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(event) => {
            event.preventDefault();
            setDragOver(false);
            if (busy) return;
            choose(event.dataTransfer.files.item(0));
          }}
        >
          <Upload className="size-6 text-accent-foreground" aria-hidden="true" />
          <p className="text-body text-foreground">Drop a PDF, Word, text, or Markdown file</p>
          <p className="text-body-sm text-muted-foreground">Up to 25 MB. Spreadsheets belong in Data Explorer.</p>
          <input
            id={inputId}
            className="sr-only"
            type="file"
            accept=".pdf,.docx,.txt,.md,.markdown,application/pdf,text/plain,text/markdown"
            disabled={busy}
            onChange={(event) => {
              choose(event.target.files?.item(0) ?? null);
              event.target.value = "";
            }}
          />
          <label htmlFor={inputId} className={secondaryActionClass}>
            Choose file
          </label>
        </div>
        {file ? (
          <div className="flex items-center gap-3 rounded-xl border border-card-border bg-card px-4 py-3 shadow-sm">
            <FileText className="size-5 shrink-0 text-accent-foreground" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <p className="truncate text-body text-foreground">{file.name}</p>
              <p className="text-body-sm text-muted-foreground">{formatBytes(file.size)}</p>
            </div>
            <button type="button" className="inline-flex size-10 items-center justify-center rounded-lg hover:bg-muted" aria-label="Remove file" onClick={() => choose(null)}>
              <X className="size-4" aria-hidden="true" />
            </button>
          </div>
        ) : null}
        <div>
          <button
            type="button"
            className={`${primaryActionClass} disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground`}
            disabled={!file || busy}
            onClick={() => void upload()}
          >
            {busy ? "Processing…" : "Upload"}
          </button>
        </div>
      </section>
      <DocumentList documents={documents} onDelete={(document) => void remove(document)} />
    </div>
  );
}

export function DocumentList({
  documents,
  onDelete,
}: {
  documents: KnowledgeDocument[] | null;
  onDelete?: (document: KnowledgeDocument) => void;
}) {
  return (
    <section aria-labelledby="document-library" className="rounded-xl border border-card-border bg-card shadow-sm">
      <div className="border-b border-border px-5 py-4">
        <h2 id="document-library" className="text-h4 text-card-foreground">
          Documents
        </h2>
      </div>
      {documents === null ? (
        <p className="px-5 py-8 text-body text-muted-foreground">Loading documents…</p>
      ) : documents.length === 0 ? (
        <p className="px-5 py-8 text-body text-muted-foreground">No documents yet. Upload a PDF, Word, text, or Markdown file.</p>
      ) : (
        <ul className="divide-y divide-border">
          {documents.map((document) => (
            <li key={document.id} className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-start">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Link href={`/knowledge/${document.id}`} className="truncate text-body text-link no-underline hover:underline">
                    {document.filename}
                  </Link>
                  <DocumentStatus status={document.status} />
                </div>
                <p className="mt-1 text-caption text-muted-foreground">
                  {formatTimestamp(document.created_at)} · {formatBytes(document.file_size)}
                  {document.status === "ready" ? ` · ${document.chunk_count} ${document.chunk_count === 1 ? "passage" : "passages"}` : ""}
                </p>
                {document.error_detail ? (
                  <p className="mt-2 text-body-sm text-danger">{document.error_detail}</p>
                ) : null}
              </div>
              {onDelete ? (
                <button type="button" className="text-body-sm text-danger" onClick={() => onDelete(document)}>
                  Delete
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function DocumentStatus({ status }: { status: string }) {
  const tone = status === "ready" || status === "processing" || status === "failed" ? TONE[status] : TONE.processing;
  const label = status === "ready" ? "Ready" : status === "processing" ? "Processing" : status === "failed" ? "Failed" : status;
  return <span className={cn("inline-flex items-center rounded-md border px-2 py-0.5 text-caption", tone)}>{label}</span>;
}
