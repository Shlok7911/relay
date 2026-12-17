import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { AssistantTranscript } from "@/components/assistant/assistant-transcript";
import {
  SourceViewer,
  selectedSourceFromCitation,
} from "@/components/assistant/source-viewer";
import {
  documentDisplayTitle,
  inlineCitationLabels,
  unansweredSuggestions,
  type Citation,
} from "@/lib/assistant/answer";
import { adjacentChunks, documentFormatLabel } from "@/lib/knowledge/client-load";
import type { KnowledgeChunk } from "@/lib/knowledge/parse";
import {
  parseUnifiedResponse,
  type UnifiedAssistantResponse,
} from "@/lib/assistant/query";

const DOC = "11111111-1111-4111-8111-111111111111";
const DOC_B = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CHUNK = "22222222-2222-4222-8222-222222222222";
const CHUNK_B = "33333333-3333-4333-8333-333333333333";
const DATASET = "44444444-4444-4444-8444-444444444444";
const VERSION = "55555555-5555-4555-8555-555555555555";
const TABLE = "66666666-6666-4666-8666-666666666666";

function citation(overrides: Partial<Citation> = {}): Citation {
  return {
    marker: 1,
    document_id: DOC,
    chunk_id: CHUNK,
    filename: "Contract_SLA.pdf",
    page: 2,
    section: null,
    chunk_index: 0,
    excerpt: "Acknowledgement within 30 minutes.",
    similarity: 0.9,
    ...overrides,
  };
}

function unifiedPayload(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    status: "answered",
    question: "What is the Priority 1 SLA?",
    interpreted_intent: "Find Priority 1 SLA",
    answer: "Acknowledgement within 30 minutes. [1]",
    route: "documents",
    routing: {
      route: "documents",
      interpreted_intent: "Find Priority 1 SLA",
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
    suggested_questions: ["What is the Priority 2 SLA?", "What is the Priority 1 SLA?"],
    applied_filters: [],
    matched_record_count: 0,
    excluded_record_count: 0,
    conversation_context: {
      original_question: "What is the Priority 1 SLA?",
      interpreted_intent: "Find Priority 1 SLA",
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
    sources_used: ["Contract_SLA.pdf"],
    ...overrides,
  };
}

describe("inline citation labels", () => {
  it("uses the document title instead of a bare marker number", () => {
    assert.equal(documentDisplayTitle("Contract_SLA.pdf"), "Contract SLA");
    assert.equal(documentDisplayTitle("contract_CTR-2026-011.md"), "contract CTR-2026-011");
    const labels = inlineCitationLabels([citation()]);
    assert.equal(labels.get(CHUNK), "Contract SLA");
  });

  it("distinguishes multiple passages from the same titled document", () => {
    const labels = inlineCitationLabels([
      citation({ chunk_id: CHUNK, page: 2, chunk_index: 0 }),
      citation({ marker: 2, chunk_id: CHUNK_B, page: 4, chunk_index: 1 }),
    ]);
    assert.equal(labels.get(CHUNK), "Contract SLA · p. 2");
    assert.equal(labels.get(CHUNK_B), "Contract SLA · p. 4");
  });

  it("keeps document and chunk ids on rendered citation controls", () => {
    const parsed = parseUnifiedResponse(unifiedPayload());
    assert.ok(parsed);
    const html = renderToStaticMarkup(
      <AssistantTranscript
        messages={[{ id: "1", role: "unified", result: parsed }]}
        onCitationSelect={() => undefined}
      />,
    );
    assert.match(html, /Sources &amp; Evidence/);
    assert.match(html, /Contract_SLA\.pdf/);
    assert.doesNotMatch(html, /\[Contract SLA\]/);
    assert.match(html, new RegExp(`data-document-id="${DOC}"`));
    assert.match(html, new RegExp(`data-chunk-id="${CHUNK}"`));
    assert.doesNotMatch(html, /\/knowledge\//);
    assert.doesNotMatch(html, />\[1\]</);
  });

  it("does not invent a citation when the marker has no source", () => {
    const parsed = parseUnifiedResponse(
      unifiedPayload({
        answer: "No source for this claim. [9]",
        citations: [],
      }),
    );
    assert.ok(parsed);
    const html = renderToStaticMarkup(
      <AssistantTranscript messages={[{ id: "1", role: "unified", result: parsed }]} />,
    );
    assert.match(html, /\[9\]/);
    assert.doesNotMatch(html, /data-document-id/);
  });
});

describe("follow-up suggestions", () => {
  it("hides suggestions that were already asked", () => {
    assert.deepEqual(
      unansweredSuggestions(
        ["What is the Priority 2 SLA?", "What is the Priority 1 SLA?"],
        ["What is the Priority 1 SLA?"],
      ),
      ["What is the Priority 2 SLA?"],
    );
  });

  it("renders only unanswered continue chips", () => {
    const parsed = parseUnifiedResponse(unifiedPayload()) as UnifiedAssistantResponse;
    const html = renderToStaticMarkup(
      <AssistantTranscript
        messages={[{ id: "1", role: "unified", result: parsed }]}
        priorUserQuestions={["What is the Priority 1 SLA?"]}
      />,
    );
    assert.match(html, /Priority 2 SLA/);
    assert.doesNotMatch(html, /Continue[\s\S]*Priority 1 SLA/);
  });
});

describe("source viewer and chunk selection", () => {
  it("maps a citation to document and chunk ids for the panel", () => {
    const selected = selectedSourceFromCitation(citation());
    assert.equal(selected.documentId, DOC);
    assert.equal(selected.chunkId, CHUNK);
    assert.equal(selected.excerpt, "Acknowledgement within 30 minutes.");
  });

  it("selects the cited chunk and adjacent context by chunk id", () => {
    const chunks: KnowledgeChunk[] = [
      { id: "prev", chunk_index: 0, content: "Before", page: 1, section: null },
      { id: CHUNK, chunk_index: 1, content: "Acknowledgement within 30 minutes.", page: 2, section: "SLA" },
      { id: "next", chunk_index: 2, content: "After", page: 2, section: "SLA" },
    ];
    const windowed = adjacentChunks(chunks, CHUNK, 1);
    assert.equal(windowed.cited?.id, CHUNK);
    assert.equal(windowed.before[0]?.content, "Before");
    assert.equal(windowed.after[0]?.content, "After");
  });

  it("labels formats for PDF, DOCX, markdown, and text", () => {
    assert.equal(documentFormatLabel("application/pdf"), "PDF");
    assert.equal(documentFormatLabel("application/vnd.openxmlformats-officedocument.wordprocessingml.document"), "DOCX");
    assert.equal(documentFormatLabel("text/markdown"), "Markdown");
    assert.equal(documentFormatLabel("text/plain"), "Text");
  });

  it("renders loading and unavailable panel states", () => {
    const loading = renderToStaticMarkup(
      <SourceViewer selection={selectedSourceFromCitation(citation())} onClose={() => undefined} />,
    );
    assert.match(loading, /Loading source/);
    assert.match(loading, /Contract SLA/);
    assert.match(loading, /Close/);
  });

  it("keeps structured calculation metadata when citations are present", () => {
    const parsed = parseUnifiedResponse(
      unifiedPayload({
        route: "hybrid",
        answer: "Engineering spent QAR 2,000. [1]",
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
          warnings: [],
          exclusions: { total_excluded: 1 },
          columns_used: [],
        },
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
      }),
    );
    assert.ok(parsed);
    const html = renderToStaticMarkup(
      <AssistantTranscript messages={[{ id: "1", role: "unified", result: parsed }]} />,
    );
    assert.match(html, /How this was calculated/);
    assert.match(html, /Sources &amp; Evidence/);
    assert.match(html, /Contract_SLA\.pdf/);
    assert.match(html, /QAR 2,000/);
  });

  it("hides empty document citations and still shows the dataset", () => {
    const parsed = parseUnifiedResponse(
      unifiedPayload({
        route: "hybrid",
        question: "How many employees are in each department?",
        answer: "There are 170 employees across 7 departments.",
        citations: [
          citation({
            filename: "recruitment_and_onboarding_policy.md",
            excerpt: "| --- | --- |",
            section: null,
          }),
          citation({
            marker: 2,
            chunk_id: CHUNK_B,
            filename: "leave_and_time_off_policy.md",
            section: "Annual leave",
            excerpt: "Annual leave is 25 working days per full year, pro-rated.",
          }),
        ],
        structured_evidence: {
          status: "answered",
          interpreted_intent: "Employee count by department",
          sources: [
            {
              dataset_id: DATASET,
              dataset_name: "employee_directory",
              version_id: VERSION,
              version_number: 4,
              table_id: TABLE,
              table_name: "employees",
              filename: "employees.csv",
            },
          ],
          applied_filters: [],
          aggregations: [
            {
              alias: "record_count",
              label: "COUNT(DISTINCT person_id)",
              function: "count",
              table_id: TABLE,
              table_name: "employees",
              column_id: CHUNK,
              column_name: "person_id",
              value: 170,
              currency: null,
              excluded_count: 0,
            },
          ],
          result_columns: [],
          rows: [],
          row_count: 7,
          matched_record_count: 170,
          excluded_record_count: 0,
          warnings: [],
          exclusions: { total_excluded: 0 },
          columns_used: [],
        },
        structured_sources: [
          {
            dataset_id: DATASET,
            dataset_name: "employee_directory",
            version_id: VERSION,
            version_number: 4,
            table_id: TABLE,
            table_name: "employees",
            filename: "employees.csv",
          },
          {
            dataset_id: "",
            dataset_name: " ",
            version_id: null,
            version_number: null,
            table_id: null,
            table_name: null,
            filename: null,
          },
        ],
      }),
    );
    assert.ok(parsed);
    assert.equal(parsed.citations.length, 1);
    assert.equal(parsed.citations[0].filename, "leave_and_time_off_policy.md");
    assert.equal(parsed.structured_sources.length, 1);
    const html = renderToStaticMarkup(
      <AssistantTranscript messages={[{ id: "1", role: "unified", result: parsed }]} />,
    );
    assert.match(html, /Sources &amp; Evidence/);
    assert.match(html, /employee_directory/);
    assert.match(html, /version 4/);
    assert.match(html, /employees/);
    assert.match(html, /leave_and_time_off_policy\.md/);
    assert.match(html, /Annual leave/);
    assert.match(html, /COUNT\(DISTINCT person_id\)/);
    assert.doesNotMatch(html, /recruitment_and_onboarding_policy/);
  });

  it("can open sequential citations without losing document identity", () => {
    const first = selectedSourceFromCitation(citation());
    const second = selectedSourceFromCitation(
      citation({
        marker: 2,
        document_id: DOC_B,
        chunk_id: CHUNK_B,
        filename: "Procurement_Policy.md",
        excerpt: "Three bids are required.",
        page: null,
        section: "Bidding",
      }),
    );
    assert.notEqual(first.documentId, second.documentId);
    assert.notEqual(first.chunkId, second.chunkId);
    const html = renderToStaticMarkup(<SourceViewer selection={second} onClose={() => undefined} />);
    assert.match(html, /Procurement Policy/);
    assert.doesNotMatch(html, /Contract SLA/);
  });
});
