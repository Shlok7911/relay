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
    assert.doesNotMatch(html, /Open source/);
  });

  it("renders the citation, excerpt, and a link to the source document", () => {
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
    assert.match(html, new RegExp(`/knowledge/${DOC}#chunk-${CHUNK}`));
    assert.match(html, /Open source/);
    assert.match(html, /Inference/);
    assert.match(html, /The deadline is strict/);
  });
});
