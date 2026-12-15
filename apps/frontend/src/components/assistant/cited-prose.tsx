import {
  answerBlocks,
  answerSegments,
  type Citation,
} from "@/lib/assistant/answer";

export function CitedProse({
  answer,
  citations,
  onCitationSelect,
  className = "",
}: {
  answer: string;
  citations: Citation[];
  onCitationSelect?: (citation: Citation) => void;
  className?: string;
}) {
  const byMarker = new Map(citations.map((citation) => [citation.marker, citation]));
  const blocks = answerBlocks(answer);
  return (
    <div className={`flex flex-col gap-3 text-body text-foreground ${className}`.trim()}>
      {blocks.map((block, index) => {
        if (block.kind === "heading") {
          return (
            <h3 key={index} className="text-body font-semibold text-foreground">
              <InlineText text={block.text} citations={byMarker} onCitationSelect={onCitationSelect} />
            </h3>
          );
        }
        if (block.kind === "list") {
          const Tag = block.ordered ? "ol" : "ul";
          return (
            <Tag
              key={index}
              className={block.ordered ? "list-decimal space-y-1 pl-5" : "list-disc space-y-1 pl-5"}
            >
              {block.items.map((item, itemIndex) => (
                <li key={itemIndex}>
                  <InlineText text={item} citations={byMarker} onCitationSelect={onCitationSelect} />
                </li>
              ))}
            </Tag>
          );
        }
        return (
          <p key={index} className="whitespace-pre-wrap">
            <InlineText text={block.text} citations={byMarker} onCitationSelect={onCitationSelect} />
          </p>
        );
      })}
    </div>
  );
}

function InlineText({
  text,
  citations,
  onCitationSelect,
}: {
  text: string;
  citations: Map<number, Citation>;
  onCitationSelect?: (citation: Citation) => void;
}) {
  return answerSegments(text).map((segment, index) => {
    if (segment.kind === "text") {
      return <FormattedText key={index} text={segment.text} />;
    }
    const citation = citations.get(segment.marker);
    if (!citation) return <span key={index}>{`[${segment.marker}]`}</span>;
    return (
      <button
        key={index}
        type="button"
        className="mx-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded bg-surface-secondary px-1 align-super text-caption text-link"
        aria-label={`View source ${segment.marker}`}
        data-document-id={citation.document_id}
        data-chunk-id={citation.chunk_id}
        onClick={() => onCitationSelect?.(citation)}
      >
        {segment.marker}
      </button>
    );
  });
}

function FormattedText({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g).filter((part) => part.length > 0);
  return parts.map((part, index) => {
    const bold = /^\*\*([^*]+)\*\*$/.exec(part);
    if (!bold) return <span key={index}>{part}</span>;
    return (
      <strong key={index} className="font-semibold">
        {bold[1]}
      </strong>
    );
  });
}
