import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { AssistantTranscript } from "@/components/assistant/assistant-transcript";
import { answerBlocks, visibleLimitations, type Citation } from "@/lib/assistant/answer";
import { parseUnifiedResponse, type UnifiedAssistantResponse } from "@/lib/assistant/query";

const DOC = "11111111-1111-4111-8111-111111111111";
const CHUNK = "22222222-2222-4222-8222-222222222222";
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");

function citation(): Citation {
  return {
    marker: 1,
    document_id: DOC,
    chunk_id: CHUNK,
    filename: "leave_and_time_off_policy.md",
    page: null,
    section: "Leave entitlement matrix",
    chunk_index: 2,
    excerpt: "Annual leave is 25 working days per full year, pro-rated.",
    similarity: 0.91,
  };
}

function response(overrides: Record<string, unknown> = {}): UnifiedAssistantResponse {
  const parsed = parseUnifiedResponse({
    status: "answered",
    question: "What is our leave policy?",
    interpreted_intent: "Leave policy",
    answer: [
      "Employees can use these leave categories:",
      "",
      "**Annual leave**",
      "- Entitlement: 25 working days per full year, pro-rated",
      "- Approval: Manager",
      "",
      "**Sick leave**",
      "- Entitlement: Up to 10 company-paid working days per year",
      "",
      "In summary, each category has its own entitlement and approval conditions.",
    ].join("\n"),
    route: "documents",
    routing: {
      route: "documents",
      interpreted_intent: "Leave policy",
      required_capabilities: ["documents"],
      candidate_document_ids: [DOC],
      candidate_dataset_ids: [],
      clarification_question: null,
      clarification_options: [],
      reasoning_summary: "documents",
      warnings: [],
    },
    citations: [citation()],
    structured_sources: [],
    structured_evidence: null,
    conflicts: [],
    inferences: [],
    warnings: [],
    limitations: [],
    missing_evidence: [],
    clarification_question: null,
    clarification_options: [],
    suggested_questions: [],
    applied_filters: [],
    matched_record_count: 0,
    excluded_record_count: 0,
    conversation_context: {
      original_question: "What is our leave policy?",
      interpreted_intent: "Leave policy",
      last_route: "documents",
      last_status: "answered",
      candidate_document_ids: [DOC],
      candidate_dataset_ids: [],
      applied_filters: [],
      date_order: null,
      pending_clarification: null,
      pending_options: [],
      structured_memory: null,
    },
    sources_used: ["leave_and_time_off_policy.md"],
    ...overrides,
  });
  assert.ok(parsed);
  return parsed;
}

describe("conversational answer presentation", () => {
  it("splits a policy answer into headings and lists", () => {
    const blocks = answerBlocks(response().answer);
    assert.equal(blocks.filter((block) => block.kind === "heading").length, 2);
    const lists = blocks.filter((block) => block.kind === "list");
    assert.equal(lists.length, 2);
    assert.equal(lists[0]?.kind === "list" ? lists[0].items[0] : "", "Entitlement: 25 working days per full year, pro-rated");
  });

  it("renders the answer above document sources and keeps the citation clickable", () => {
    const html = renderToStaticMarkup(
      <AssistantTranscript messages={[{ id: "1", role: "unified", result: response() }]} />,
    );
    assert.match(html, /Employees can use these leave categories/);
    assert.match(html, /<h3[^>]*>[\s\S]*Annual leave/);
    assert.match(html, /25 working days per full year, pro-rated/);
    assert.match(html, /In summary, each category has its own entitlement/);
    assert.match(html, /Sources &amp; Evidence/);
    assert.match(html, /leave_and_time_off_policy\.md/);
    assert.match(html, /Annual leave is 25 working days per full year, pro-rated/);
    assert.match(html, new RegExp(`data-chunk-id="${CHUNK}"`));
    assert.doesNotMatch(html, /\[leave_and_time_off_policy\]/);
    assert.doesNotMatch(html, /Partial answer/);
    assert.doesNotMatch(html, /Limitations/);
    const answerAt = html.indexOf("Employees can use these leave categories");
    const sourcesAt = html.indexOf("Sources &amp; Evidence");
    assert.ok(answerAt >= 0 && sourcesAt > answerAt);
  });

  it("hides generic retrieval warnings and keeps a genuine gap", () => {
    assert.deepEqual(
      visibleLimitations([
        "No continuation beyond the retrieved excerpts was supplied.",
        "The available documents do not establish the workplace misconduct policy.",
      ]),
      ["The available documents do not establish the workplace misconduct policy."],
    );
    const html = renderToStaticMarkup(
      <AssistantTranscript
        messages={[
          {
            id: "1",
            role: "unified",
            result: response({
              status: "partial",
              limitations: [
                "No continuation beyond the retrieved excerpts was supplied.",
                "The available documents do not establish the workplace misconduct policy.",
              ],
              missing_evidence: ["Missing evidence does not prove a policy does not exist."],
            }),
          },
        ]}
      />,
    );
    assert.match(html, /part of this question is not covered/);
    assert.match(html, /do not establish the workplace misconduct policy/);
    assert.doesNotMatch(html, /Partial answer/);
    assert.doesNotMatch(html, /retrieved excerpts/);
    assert.doesNotMatch(html, /does not prove a policy/);
    assert.doesNotMatch(html, /bg-warning-subtle/);
    assert.match(html, /text-foreground/);
    assert.match(html, /text-muted-foreground/);
    const unexplained = renderToStaticMarkup(
      <AssistantTranscript
        messages={[
          {
            id: "2",
            role: "unified",
            result: response({
              status: "partial",
              limitations: ["No continuation beyond the retrieved excerpts was supplied."],
            }),
          },
        ]}
      />,
    );
    assert.doesNotMatch(unexplained, /part of this question is not covered/);
    assert.doesNotMatch(unexplained, /retrieved excerpts/);
  });

  it("uses the same semantic colours in light and dark themes", () => {
    const css = readFileSync(path.join(root, "src/app/globals.css"), "utf8");
    assert.match(css, /--foreground:\s*#172825/);
    assert.match(css, /--muted-foreground:\s*#53635f/);
    const dark = css.slice(css.indexOf("\n.dark"));
    assert.match(dark, /--foreground:\s*#f0f4f3/);
    assert.match(dark, /--muted-foreground:/);
    assert.doesNotMatch(css, /bg-yellow-100/);
  });
});
