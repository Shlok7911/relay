import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { AssistantTranscript } from "@/components/assistant/assistant-transcript";
import { answerSegments, citationLabel, parseAnswer } from "@/lib/assistant/answer";

const DOC = "11111111-1111-4111-8111-111111111111";
const CHUNK = "22222222-2222-4222-8222-222222222222";

describe("assistant answers", () => {
  it("splits citation markers and hides a page that was not extracted", () => {
    assert.deepEqual(answerSegments("Due in 30 days. [1]"), [
      { kind: "text", text: "Due in 30 days. " },
      { kind: "citation", marker: 1 },
    ]);
    assert.equal(
      citationLabel({
        marker: 1,
        document_id: DOC,
        chunk_id: CHUNK,
        filename: "hours.txt",
        page: null,
        section: null,
        chunk_index: 0,
        excerpt: "Closed on Sundays.",
        similarity: 0.8,
      }),
      "hours.txt",
    );
  });

  it("renders an insufficient-evidence state without a source link", () => {
    const html = renderToStaticMarkup(
      <AssistantTranscript
        messages={[
          {
            id: "1",
            role: "assistant",
            result: {
              answer: "The documents in this workspace do not contain enough information to answer that.",
              insufficient_evidence: true,
              citations: [],
              inferences: [],
            },
          },
        ]}
      />,
    );
    assert.match(html, /Not enough information/);
    assert.doesNotMatch(html, /data-document-id/);
  });

  it("renders the citation, excerpt, and inline document identity", () => {
    const parsed = parseAnswer({
      answer: "Reports are due within 30 days. [1]",
      insufficient_evidence: false,
      citations: [
        {
          marker: 1,
          document_id: DOC,
          chunk_id: CHUNK,
          filename: "hr-policy.pdf",
          page: 2,
          section: "Expenses",
          chunk_index: 0,
          excerpt: "Expense reports must be submitted within 30 days.",
          similarity: 0.91,
          workspace_id: "should-not-matter",
        },
      ],
      inferences: ["The deadline is strict."],
    });
    assert.ok(parsed);
    assert.equal("workspace_id" in parsed.citations[0], false);
    const html = renderToStaticMarkup(
      <AssistantTranscript messages={[{ id: "1", role: "assistant", result: parsed }]} />,
    );
    assert.match(html, /hr-policy\.pdf, page 2, Expenses/);
    assert.match(html, /Expense reports must be submitted within 30 days/);
    assert.doesNotMatch(html, /\[hr-policy\]/);
    assert.match(html, /View source 1/);
    assert.match(html, new RegExp(`data-document-id="${DOC}"`));
    assert.match(html, new RegExp(`data-chunk-id="${CHUNK}"`));
    assert.doesNotMatch(html, /\/knowledge\//);
    assert.match(html, /Inference/);
    assert.match(html, /The deadline is strict/);
    assert.doesNotMatch(html, /Retrieval inspection/);
  });

  it("shows the retrieved source count, a conflict, and the developer retrieval list", () => {
    const parsed = parseAnswer({
      answer: "The current per diem is EUR 75. [1] An older policy says EUR 60. [2]",
      insufficient_evidence: false,
      sources_retrieved: 2,
      conflicts: [{ summary: "The per diem amount differs.", markers: [1, 2] }],
      retrieval: [
        {
          rank: 1,
          chunk_id: CHUNK,
          document_id: DOC,
          filename: "travel-policy.md",
          page: null,
          section: "Per diem",
          similarity: 0.81,
          lexical_score: 0.4,
          kept: true,
          method: "hybrid",
          rank_before: 2,
          rank_after: 1,
          excerpt: "The travel per diem is EUR 75 per day.",
          embedding: [0.1, 0.2],
          workspace_id: "hidden",
        },
      ],
      citations: [
        {
          marker: 1,
          document_id: DOC,
          chunk_id: CHUNK,
          filename: "travel-policy.md",
          page: null,
          section: "Per diem",
          chunk_index: 0,
          excerpt: "The travel per diem is EUR 75 per day.",
          similarity: 0.81,
          version: "3",
          effective_date: "2024-01-01",
        },
        {
          marker: 2,
          document_id: DOC,
          chunk_id: "33333333-3333-4333-8333-333333333333",
          filename: "travel-policy-2022.md",
          page: null,
          section: "Per diem",
          chunk_index: 0,
          excerpt: "The travel per diem is EUR 60 per day.",
          similarity: 0.74,
          version: "2",
          effective_date: "2022-06-01",
        },
      ],
      inferences: [],
      retrieval_ms: 12.4,
      retrieval_method: "hybrid",
      reranked: true,
    });
    assert.ok(parsed);
    assert.equal(parsed.sources_retrieved, 2);
    assert.equal("embedding" in (parsed.retrieval?.[0] ?? {}), false);
    assert.equal("workspace_id" in (parsed.retrieval?.[0] ?? {}), false);
    const html = renderToStaticMarkup(
      <AssistantTranscript messages={[{ id: "1", role: "assistant", result: parsed }]} />,
    );
    assert.match(html, /2 sources retrieved from travel-policy\.md, travel-policy-2022\.md/);
    assert.match(html, /Conflicting sources/);
    assert.match(html, /The per diem amount differs/);
    assert.match(html, /version 3, effective 2024-01-01/);
    assert.match(html, /Retrieval inspection/);
    assert.match(html, /using hybrid, reranked in 12 ms/);
    assert.match(html, /Rank 2 before rerank, 1 after/);
    assert.match(html, /Similarity 0\.81/);
    assert.match(html, /Passed the similarity threshold/);
    assert.doesNotMatch(html, /hidden/);
    assert.doesNotMatch(html, /0\.1, 0\.2/);
  });
});
