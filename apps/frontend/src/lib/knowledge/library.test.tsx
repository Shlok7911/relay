import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { DocumentList } from "@/components/knowledge/document-library";
import { parseDocument, parseDocumentList } from "@/lib/knowledge/parse";
import { validateKnowledgeFile } from "@/lib/knowledge/validate-document";
import { formatTimestamp } from "@/lib/overview/format";

const DOCUMENT = {
  id: "11111111-1111-4111-8111-111111111111",
  filename: "hr-policy.pdf",
  content_type: "application/pdf",
  file_size: 1200,
  status: "ready",
  error_detail: null,
  chunk_count: 2,
  created_at: "2026-12-13T12:00:00.000Z",
  updated_at: "2026-12-13T12:00:00.000Z",
};

describe("knowledge uploads", () => {
  it("accepts the supported document types and rejects spreadsheets", () => {
    assert.equal(validateKnowledgeFile(file("policy.pdf", 10)), null);
    assert.equal(validateKnowledgeFile(file("notes.md", 10)), null);
    assert.match(validateKnowledgeFile(file("people.csv", 10)) ?? "", /Spreadsheets/);
    assert.match(validateKnowledgeFile(file("policy.pdf.txt", 10)) ?? "", /more than one extension/);
    assert.match(validateKnowledgeFile(file("empty.txt", 0)) ?? "", /empty/);
  });

  it("reads a document without keeping a workspace id", () => {
    const parsed = parseDocument({ ...DOCUMENT, workspace_id: "22222222-2222-4222-8222-222222222222" });
    assert.ok(parsed);
    assert.equal("workspace_id" in parsed, false);
    assert.equal(parseDocumentList({ documents: [DOCUMENT] })?.[0]?.filename, "hr-policy.pdf");
    assert.equal(parseDocument({ ...DOCUMENT, filename: "" }), null);
  });

  it("shows the file name, status, date, and processing error", () => {
    const html = renderToStaticMarkup(
      <DocumentList
        documents={[
          DOCUMENT,
          {
            ...DOCUMENT,
            id: "33333333-3333-4333-8333-333333333333",
            filename: "broken.docx",
            status: "failed",
            error_detail: "No text could be extracted from this document.",
            chunk_count: 0,
          },
        ]}
      />,
    );
    assert.match(html, /hr-policy\.pdf/);
    assert.match(html, /Ready/);
    assert.match(html, new RegExp(formatTimestamp(DOCUMENT.created_at)));
    assert.match(html, /broken\.docx/);
    assert.match(html, /Failed/);
    assert.match(html, /No text could be extracted/);
    assert.doesNotMatch(html, /No documents yet/);
  });
});

function file(name: string, size: number): File {
  return new File([new Uint8Array(size)], name);
}
