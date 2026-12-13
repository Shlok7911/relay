import Link from "next/link";
import { answerSegments, citationLabel, type AssistantAnswer, type Citation } from "@/lib/assistant/answer";

export type ChatMessage =
  | { id: string; role: "user"; text: string }
  | { id: string; role: "assistant"; result: AssistantAnswer }
  | { id: string; role: "error"; message: string };

export function AssistantTranscript({ messages }: { messages: ChatMessage[] }) {
  if (messages.length === 0) {
    return (
      <p className="text-body text-muted-foreground">
        Ask a question about the policies and vendor documents in this workspace.
      </p>
    );
  }
  return (
    <ol className="flex flex-col gap-4" aria-live="polite">
      {messages.map((message) => (
        <li key={message.id}>
          {message.role === "user" ? <UserMessage text={message.text} /> : null}
          {message.role === "assistant" ? <AssistantMessage result={message.result} /> : null}
          {message.role === "error" ? (
            <p role="alert" className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
              {message.message}
            </p>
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
      </section>
    );
  }
  const citations = new Map(result.citations.map((citation) => [citation.marker, citation]));
  return (
    <article className="max-w-3xl rounded-xl border border-card-border bg-card px-4 py-4 shadow-sm">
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
    </article>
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
