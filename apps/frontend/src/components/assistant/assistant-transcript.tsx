import Link from "next/link";
import { StructuredAnswer } from "@/components/assistant/structured-answer";
import { UnifiedAnswer } from "@/components/assistant/unified-answer";
import {
  answerSegments,
  citationLabel,
  sourceCountLabel,
  type AssistantAnswer,
  type Citation,
  type RetrievalHit,
} from "@/lib/assistant/answer";
import type { UnifiedAssistantResponse } from "@/lib/assistant/query";
import type { StructuredQueryResult } from "@/lib/assistant/structured";

export type ChatMessage =
  | { id: string; role: "user"; text: string }
  | { id: string; role: "assistant"; result: AssistantAnswer }
  | { id: string; role: "unified"; result: UnifiedAssistantResponse }
  | { id: string; role: "structured"; result: StructuredQueryResult }
  | { id: string; role: "error"; message: string; retryQuestion?: string };

export function AssistantTranscript({
  messages,
  onClarificationSelect,
  onRetry,
  onUnifiedClarification,
}: {
  messages: ChatMessage[];
  onClarificationSelect?: (option: string, originalQuestion: string) => void;
  onRetry?: (question: string) => void;
  onUnifiedClarification?: (option: string) => void;
}) {
  if (messages.length === 0) {
    return (
      <p className="text-body text-muted-foreground">
        Ask a question about this workspace. Relay searches documents and business data automatically.
      </p>
    );
  }
  return (
    <ol className="flex flex-col gap-4" aria-live="polite">
      {messages.map((message) => (
        <li key={message.id}>
          {message.role === "user" ? <UserMessage text={message.text} /> : null}
          {message.role === "assistant" ? <AssistantMessage result={message.result} /> : null}
          {message.role === "unified" ? (
            <UnifiedAnswer
              result={message.result}
              onClarificationSelect={onUnifiedClarification}
              onRetry={
                message.result.status === "provider_error"
                  ? () => onRetry?.(message.result.conversation_context.original_question ?? message.result.question)
                  : undefined
              }
            />
          ) : null}
          {message.role === "structured" ? (
            <StructuredAnswer result={message.result} onClarificationSelect={onClarificationSelect} />
          ) : null}
          {message.role === "error" ? (
            <div role="alert" className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
              <p>{message.message}</p>
              {message.retryQuestion && onRetry ? (
                <button
                  type="button"
                  onClick={() => onRetry(message.retryQuestion!)}
                  className="mt-2 rounded-lg border border-border bg-card px-3 py-1.5 text-body-sm text-foreground hover:bg-surface-secondary"
                >
                  Retry
                </button>
              ) : null}
            </div>
          ) : null}
        </li>
      ))}
    </ol>
  );
}

function UserMessage({ text }: { text: string }) {
  return (
    <div className="ml-auto max-w-2xl rounded-xl bg-accent px-4 py-3 text-body text-accent-foreground">
      {text}
    </div>
  );
}

function AssistantMessage({ result }: { result: AssistantAnswer }) {
  if (result.insufficient_evidence) {
    return (
      <section role="status" className="max-w-3xl rounded-xl border border-info-border bg-info-background px-4 py-4">
        <h2 className="text-h4 text-foreground">Not enough information</h2>
        <p className="mt-2 whitespace-pre-wrap text-body text-foreground">{result.answer}</p>
        <SourceSummary result={result} />
        <RetrievalInspection result={result} />
      </section>
    );
  }
  const citations = new Map(result.citations.map((citation) => [citation.marker, citation]));
  const conflicts = result.conflicts ?? [];
  return (
    <article className="max-w-3xl rounded-xl border border-card-border bg-card px-4 py-4 shadow-sm">
      <SourceSummary result={result} />
      <p className="whitespace-pre-wrap text-body text-foreground">
        {answerSegments(result.answer).map((segment, index) => {
          if (segment.kind === "text") return <span key={index}>{segment.text}</span>;
          const citation = citations.get(segment.marker);
          if (!citation) return <span key={index}>{`[${segment.marker}]`}</span>;
          return (
            <a key={index} href={`#source-${citation.chunk_id}`} className="text-link">
              [{segment.marker}]
            </a>
          );
        })}
      </p>
      {result.inferences.length > 0 ? (
        <div className="mt-4 border-t border-border pt-3">
          <h3 className="text-label text-muted-foreground uppercase">Inference</h3>
          <ul className="mt-2 flex flex-col gap-1">
            {result.inferences.map((inference) => (
              <li key={inference} className="text-body-sm text-foreground">
                {inference}
              </li>
            ))}
          </ul>
          <p className="mt-1 text-caption text-muted-foreground">These points go beyond a direct quotation.</p>
        </div>
      ) : null}
      {conflicts.length > 0 ? (
        <section className="mt-4 rounded-lg border border-warning-border bg-warning-subtle px-3 py-3" role="status">
          <h3 className="text-label text-muted-foreground uppercase">Conflicting sources</h3>
          <ul className="mt-2 flex flex-col gap-1">
            {conflicts.map((conflict) => (
              <li key={conflict.summary} className="text-body-sm text-foreground">
                {conflict.summary}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      <div className="mt-4 border-t border-border pt-3">
        <h3 className="text-label text-muted-foreground uppercase">Sources</h3>
        <ul className="mt-2 flex flex-col gap-2">
          {result.citations.map((citation) => (
            <li key={citation.chunk_id}>
              <SourceCitation citation={citation} />
            </li>
          ))}
        </ul>
      </div>
      <RetrievalInspection result={result} />
    </article>
  );
}

function SourceSummary({ result }: { result: AssistantAnswer }) {
  if (typeof result.sources_retrieved !== "number") return null;
  const names = [...new Set(result.citations.map((citation) => citation.filename))];
  return (
    <p className="mb-2 text-caption text-muted-foreground">
      {sourceCountLabel(result.sources_retrieved)}
      {names.length > 0 ? ` from ${names.join(", ")}` : ""}
    </p>
  );
}

function RetrievalInspection({ result }: { result: AssistantAnswer }) {
  const hits = result.retrieval ?? [];
  if (hits.length === 0) return null;
  const method = result.retrieval_method ? ` using ${result.retrieval_method}` : "";
  const reranked = result.reranked ? ", reranked" : "";
  const latency =
    typeof result.retrieval_ms === "number" ? ` in ${Math.round(result.retrieval_ms)} ms` : "";
  return (
    <details className="mt-4 rounded-lg border border-border bg-surface-secondary px-3 py-2">
      <summary className="cursor-pointer text-body-sm text-foreground">Retrieval inspection</summary>
      <p className="mt-2 text-caption text-muted-foreground">
        Developer retrieval trace{method}
        {reranked}
        {latency}.
      </p>
      <ol className="mt-2 flex flex-col gap-3">
        {hits.map((hit) => (
          <li key={`${hit.rank}-${hit.chunk_id}`}>
            <RetrievalRow hit={hit} />
          </li>
        ))}
      </ol>
    </details>
  );
}

function RetrievalRow({ hit }: { hit: RetrievalHit }) {
  const place = [hit.page !== null ? `page ${hit.page}` : null, hit.section].filter(Boolean).join(", ");
  const ranks =
    hit.rank_before && hit.rank_after && hit.rank_before !== hit.rank_after
      ? `Rank ${hit.rank_before} before rerank, ${hit.rank_after} after.`
      : null;
  return (
    <div>
      <p className="text-body-sm text-foreground">
        {hit.rank}. {hit.filename}
        {place ? `, ${place}` : ""}
      </p>
      <p className="text-caption text-muted-foreground">
        {hit.method ? `${hit.method}. ` : ""}
        Similarity {hit.similarity.toFixed(2)}
        {hit.lexical_score > 0 ? `, keyword score ${hit.lexical_score.toFixed(2)}` : ""}
        {hit.kept ? ". Passed the similarity threshold." : ". Below the similarity threshold."}
        {ranks ? ` ${ranks}` : ""}
      </p>
      <p className="mt-1 whitespace-pre-wrap text-body-sm text-foreground">{hit.excerpt}</p>
    </div>
  );
}

function SourceCitation({ citation }: { citation: Citation }) {
  return (
    <details id={`source-${citation.chunk_id}`} className="rounded-lg border border-border bg-surface-secondary px-3 py-2">
      <summary className="cursor-pointer text-body-sm text-foreground">
        [{citation.marker}] {citationLabel(citation)}
      </summary>
      <p className="mt-2 whitespace-pre-wrap text-body-sm text-foreground">{citation.excerpt}</p>
      <Link
        href={`/knowledge/${citation.document_id}#chunk-${citation.chunk_id}`}
        className="mt-2 inline-flex text-body-sm text-link no-underline hover:underline"
      >
        Open source
      </Link>
    </details>
  );
}
