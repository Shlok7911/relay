import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { AssistantTranscript } from "@/components/assistant/assistant-transcript";
import { AssistantLoadingStatus } from "@/components/assistant/assistant-chat";
import {
  buildUnifiedRequest,
  parseUnifiedResponse,
  submitUnifiedQuery,
  type UnifiedAssistantResponse,
} from "@/lib/assistant/query";
import { formatCellValue } from "@/lib/assistant/structured";

const DOC = "11111111-1111-4111-8111-111111111111";
const CHUNK = "22222222-2222-4222-8222-222222222222";
const DATASET = "33333333-3333-4333-8333-333333333333";
const VERSION = "44444444-4444-4444-8444-444444444444";
const TABLE = "55555555-5555-4555-8555-555555555555";

function context(overrides: Record<string, unknown> = {}) {
  return {
    original_question: "What was the total engineering expenditure in 2025?",
    interpreted_intent: "Sum engineering spend in 2025",
    last_route: "structured_data",
    last_status: "answered",
    candidate_document_ids: [],
    candidate_dataset_ids: [DATASET],
    applied_filters: ["department = Engineering"],
    date_order: null,
    pending_clarification: null,
    pending_options: [],
    ...overrides,
  };
}

function payload(overrides: Record<string, unknown> = {}) {
  return {
    status: "answered",
    question: "What was the total engineering expenditure in 2025?",
    interpreted_intent: "Sum engineering spend",
    answer: "Engineering spent QAR 2,000. [1]",
    route: "hybrid",
    routing: {
      route: "hybrid",
      interpreted_intent: "Compare policy and spend",
      required_capabilities: ["documents", "structured_data"],
      candidate_document_ids: [DOC],
      candidate_dataset_ids: [DATASET],
      clarification_question: null,
      clarification_options: [],
      reasoning_summary: "hybrid",
      warnings: [],
    },
    citations: [
      {
        marker: 1,
        document_id: DOC,
        chunk_id: CHUNK,
        filename: "travel-policy.md",
        page: 2,
        section: "Limits",
        chunk_index: 0,
        excerpt: "Reimbursements above QAR 500 require extra approval.",
        similarity: 0.88,
      },
    ],
    structured_sources: [
      {
        dataset_id: DATASET,
        dataset_name: "Expenses",
        version_id: VERSION,
        version_number: 2,
        table_id: TABLE,
        table_name: "reimbursements",
        filename: "expenses.csv",
      },
    ],
    structured_evidence: {
      status: "answered",
      interpreted_intent: "Sum QAR spend",
      sources: [
        {
          dataset_id: DATASET,
          dataset_name: "Expenses",
          version_id: VERSION,
          version_number: 2,
          table_id: TABLE,
          table_name: "reimbursements",
          filename: "expenses.csv",
        },
      ],
      applied_filters: ["currency = QAR"],
      aggregations: [
        {
          alias: "total_qar",
          label: "Total expenditure",
          function: "sum",
          table_id: TABLE,
          table_name: "reimbursements",
          column_id: DOC,
          column_name: "amount",
          value: 2000,
          currency: "QAR",
          excluded_count: 0,
        },
      ],
      result_columns: [
        { key: "department", label: "department", data_type: "string", is_aggregation: false },
        { key: "total_qar", label: "Total expenditure", data_type: "decimal", is_aggregation: true },
      ],
      rows: [{ department: "Engineering", total_qar: 2000 }],
      row_count: 1,
      matched_record_count: 4,
      excluded_record_count: 1,
      warnings: ["One formula cell was skipped."],
      exclusions: { total_excluded: 1 },
    },
    conflicts: [
      {
        classification: "apparent_discrepancy",
        summary: "Recorded reimbursements exceed the documented approval threshold.",
        document_markers: [1],
        structured_labels: ["Total expenditure"],
      },
    ],
    inferences: ["The recorded amount is above the policy threshold."],
    warnings: ["One formula cell was skipped."],
    missing_evidence: [],
    clarification_question: null,
    clarification_options: [],
    applied_filters: ["currency = QAR"],
    matched_record_count: 4,
    excluded_record_count: 1,
    conversation_context: context(),
    sources_used: ["travel-policy.md", "Expenses v2, table reimbursements"],
    ...overrides,
  };
}

function renderUnified(result: UnifiedAssistantResponse) {
  return renderToStaticMarkup(
    <AssistantTranscript messages={[{ id: "1", role: "unified", result }]} />,
  );
}

describe("unified assistant query", () => {
  it("parses a hybrid response and keeps backend citation markers", () => {
    const parsed = parseUnifiedResponse(payload());
    assert.ok(parsed);
    assert.equal(parsed.route, "hybrid");
    assert.equal(parsed.citations[0].marker, 1);
    assert.equal(parsed.structured_evidence?.aggregations[0].value, 2000);
    const html = renderUnified(parsed);
    assert.match(html, /Engineering spent QAR 2,000/);
    assert.match(html, /Sources &amp; Evidence/);
    assert.doesNotMatch(html, /\[travel-policy\]/);
    assert.match(html, /travel-policy\.md/);
    assert.match(html, /QAR 2,000/);
    assert.match(html, /Apparent discrepancy/);
    assert.match(html, /How this was calculated/);
    assert.match(html, /Documents and business data/);
    assert.match(html, new RegExp(`data-document-id="${DOC}"`));
    assert.match(html, new RegExp(`data-chunk-id="${CHUNK}"`));
  });

  it("renders every answer status", () => {
    const statuses = [
      ["answered", /Documents and business data/],
      ["partial", /part of this question is not covered/],
      ["clarification_needed", /Clarification needed/],
      ["insufficient_evidence", /Not enough supporting evidence/],
      ["unsupported", /Outside current capabilities/],
      ["provider_error", /Assistant unavailable/],
    ] as const;
    for (const [status, pattern] of statuses) {
      const parsed = parseUnifiedResponse(
        payload({
          status,
          route: status === "clarification_needed" ? "clarification" : "hybrid",
          clarification_question: status === "clarification_needed" ? "Which period?" : null,
          clarification_options: status === "clarification_needed" ? ["2024", "2025"] : [],
          limitations: status === "partial" ? ["The available documents do not establish the procurement requirement."] : [],
          answer: "Status body.",
        }),
      );
      assert.ok(parsed, status);
      const html = renderUnified(parsed);
      assert.match(html, pattern);
      if (status === "partial") assert.doesNotMatch(html, /Partial answer/);
    }
  });

  it("renders clarification chips without discarding the original question in context", () => {
    const parsed = parseUnifiedResponse(
      payload({
        status: "clarification_needed",
        route: "clarification",
        answer: "Which currency?",
        clarification_question: "Which currency should I use?",
        clarification_options: ["QAR", "USD"],
        conversation_context: context({
          pending_clarification: "Which currency should I use?",
          pending_options: ["QAR", "USD"],
        }),
      }),
    );
    assert.ok(parsed);
    assert.equal(parsed.conversation_context.original_question, "What was the total engineering expenditure in 2025?");
    const html = renderUnified(parsed);
    assert.match(html, /Which currency should I use\?/);
    assert.match(html, /QAR/);
    assert.match(html, /USD/);
  });

  it("shows retry on provider errors and malformed payloads are rejected", () => {
    const parsed = parseUnifiedResponse(payload({ status: "provider_error", answer: "The assistant timed out." }));
    assert.ok(parsed);
    assert.match(renderUnified(parsed), /Retry/);
    assert.equal(parseUnifiedResponse({ status: "answered" }), null);
    assert.equal(parseUnifiedResponse(payload({ answer: "   " })), null);
    assert.equal(parseUnifiedResponse(payload({ conversation_context: null })), null);
  });

  it("submits through the unified endpoint and keeps follow-up context", async () => {
    const parsed = parseUnifiedResponse(payload());
    assert.ok(parsed);
    const calls: unknown[] = [];
    const fakeFetch: typeof fetch = async (input, init) => {
      calls.push({ url: String(input), body: init?.body });
      return new Response(JSON.stringify(payload()), { status: 200, headers: { "content-type": "application/json" } });
    };
    const result = await submitUnifiedQuery("Break that down by quarter.", parsed.conversation_context, fakeFetch);
    assert.equal(result.ok, true);
    assert.equal(calls.length, 1);
    const sent = JSON.parse(String((calls[0] as { body: string }).body));
    assert.equal(sent.question, "Break that down by quarter.");
    assert.equal(sent.conversation_context.original_question, parsed.conversation_context.original_question);
    assert.equal((calls[0] as { url: string }).url, "/api/relay/assistant/query");
    assert.deepEqual(buildUnifiedRequest("Hello", null), { question: "Hello" });
  });

  it("renders loading copy and formats dates without inventing values", () => {
    const html = renderToStaticMarkup(<AssistantLoadingStatus step={0} />);
    assert.match(html, /Thinking/);
    assert.equal(formatCellValue("2025-04-01T00:00:00Z", "date"), "2025-04-01");
  });

  it("shows a non-comparable comparison without calling it a variance", () => {
    const parsed = parseUnifiedResponse(
      payload({
        answer: "Operating expenses and transaction expenditure share 2025 quarters. No variance was calculated.",
        structured_evidence: {
          ...payload().structured_evidence,
          comparison: {
            mode: "aligned",
            comparable: false,
            variance_calculated: false,
            reason: "Reported operating expenses and transaction expenditure are different metrics.",
            sign_convention: null,
            left_metric: "operating expenses",
            right_metric: "transaction expenditure",
            left_dataset: "financial quarterly summary",
            right_dataset: "expense transactions",
            left_date_dimension: "fiscal_year/fiscal_quarter",
            right_date_dimension: "transaction_date",
          },
          result_columns: [
            { key: "period", label: "Period", data_type: "string", is_aggregation: false },
            { key: "variance", label: "Variance", data_type: "decimal", is_aggregation: true },
          ],
          rows: [{ period: "2025-Q1", variance: "" }],
        },
        conversation_context: context({
          structured_memory: {
            metric_id: "operating_expenses",
            secondary_metric_id: "transaction_expenditure",
            budget_stem: null,
            grain: "quarter",
            period_start: "2025-01-01",
            period_end: "2025-12-31",
            period_label: "2025",
            group_by: [],
            filters: [],
            comparison: true,
            aggregation: "sum",
            dataset_name: "financial_quarterly_summary",
          },
        }),
      }),
    );
    assert.ok(parsed);
    assert.equal(parsed.structured_evidence?.comparison?.comparable, false);
    assert.equal(parsed.conversation_context.structured_memory?.metric_id, "operating_expenses");
    const html = renderUnified(parsed);
    assert.match(html, /Same periods, not a variance/);
    assert.match(html, /different metrics/);
    assert.match(html, /No variance was calculated/);
    assert.doesNotMatch(html, /Directly comparable/);
    assert.doesNotMatch(html, /Variance<\/th>/);
  });

  it("parses execution status without exposing the graph path in the UI", () => {
    const parsed = parseUnifiedResponse(
      payload({
        execution: {
          branch: "documents",
          nodes: ["load_context", "route", "documents", "validate_evidence", "synthesize", "validate_answer"],
          retry_count: 0,
          duration_ms: 12,
          validation_status: "passed",
          continuity: "fresh",
          abstention_reason: null,
        },
      }),
    );
    if (parsed == null) {
      throw new Error("response was not parsed");
    }
    assert.equal(parsed.execution?.branch, "documents");
    const html = renderUnified(parsed);
    assert.doesNotMatch(html, /How this was routed/);
    assert.doesNotMatch(html, /Path: load_context/);
    assert.equal(parseUnifiedResponse(payload())?.execution ?? null, null);
  });

  it("renders an empty assistant transcript as null without a source-mode toggle", () => {
    const html = renderToStaticMarkup(<AssistantTranscript messages={[]} />);
    assert.equal(html, "");
    assert.doesNotMatch(html, /Business Data/);
    assert.doesNotMatch(html, /Assistant source mode/);
  });
});
