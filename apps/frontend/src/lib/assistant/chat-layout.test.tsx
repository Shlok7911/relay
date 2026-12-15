import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import {
  ASSISTANT_COLUMN_CLASS,
  AssistantEmptyState,
  AssistantLoadingStatus,
  COMPOSER_MAX_HEIGHT_PX,
  EXAMPLE_PROMPTS,
  resizeComposerTextarea,
} from "@/components/assistant/assistant-chat";
import { AssistantTranscript } from "@/components/assistant/assistant-transcript";
const DOC = "11111111-1111-4111-8111-111111111111";
const CHUNK = "22222222-2222-4222-8222-222222222222";
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");

function pageSource() {
  return readFileSync(path.join(root, "app/assistant/page.tsx"), "utf8");
}

function chatSource() {
  return readFileSync(path.join(root, "components/assistant/assistant-chat.tsx"), "utf8");
}

describe("assistant chat layout refinement", () => {
  it("removes the old Assistant heading and introductory paragraph from the page", () => {
    const source = pageSource();
    assert.doesNotMatch(source, /<h1[^>]*>Assistant<\/h1>/);
    assert.doesNotMatch(source, /Ask in plain language/);
    assert.doesNotMatch(source, /evidence-backed answer/);
    assert.match(source, /AssistantChat/);
    assert.match(source, /100dvh-var\(--header-height\)/);
  });

  it("centers conversation and composer on a ~800px column", () => {
    assert.match(ASSISTANT_COLUMN_CLASS, /max-w-\[50rem\]/);
    const source = chatSource();
    assert.match(source, /ASSISTANT_COLUMN_CLASS/);
    assert.match(source, /rounded-3xl/);
    assert.match(source, /rows=\{1\}/);
    assert.match(source, /resizeComposerTextarea/);
    assert.match(source, /Ask Relay/);
  });

  it("renders a minimal empty state with supported example prompts", () => {
    const html = renderToStaticMarkup(<AssistantEmptyState onSelect={() => undefined} />);
    assert.match(html, /What would you like to know\?/);
    for (const prompt of EXAMPLE_PROMPTS) {
      assert.match(html, new RegExp(prompt.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
    }
    assert.doesNotMatch(html, /Ask in plain language/);
  });

  it("aligns user messages right and assistant responses left", () => {
    const html = renderToStaticMarkup(
      <AssistantTranscript
        messages={[
          { id: "u1", role: "user", text: "What is the leave policy?" },
          {
            id: "a1",
            role: "assistant",
            result: {
              answer: "Leave accrues monthly. [1]",
              insufficient_evidence: false,
              citations: [
                {
                  marker: 1,
                  document_id: DOC,
                  chunk_id: CHUNK,
                  filename: "leave-policy.md",
                  page: 1,
                  section: "Accrual",
                  chunk_index: 0,
                  excerpt: "Leave accrues monthly.",
                  similarity: 0.9,
                },
              ],
              inferences: [],
            },
          },
        ]}
      />,
    );
    assert.match(html, /justify-end/);
    assert.match(html, /justify-start/);
    assert.match(html, /bg-accent/);
    assert.match(html, /user-message/);
    assert.match(html, /select-text/);
    assert.match(html, /max-w-\[85%\]/);
    const css = readFileSync(path.join(root, "app/globals.css"), "utf8");
    assert.match(css, /\.user-message::selection/);
    assert.match(css, /\.composer-field::selection/);
    assert.match(html, /What is the leave policy\?/);
    assert.match(html, /Leave accrues monthly/);
    assert.match(html, /data-document-id/);
    assert.doesNotMatch(html, /border-card-border bg-card shadow-sm/);
  });

  it("keeps loading copy compact and animates thinking dots", () => {
    assert.match(renderToStaticMarkup(<AssistantLoadingStatus step={0} />), /Thinking\./);
    assert.match(renderToStaticMarkup(<AssistantLoadingStatus step={1} />), /Thinking\.\./);
    assert.match(renderToStaticMarkup(<AssistantLoadingStatus step={2} />), /Thinking\.\.\./);
  });

  it("auto-resizes the composer up to a maximum height then scrolls", () => {
    const el = {
      style: { height: "", overflowY: "" },
      scrollHeight: 80,
    } as unknown as HTMLTextAreaElement;
    resizeComposerTextarea(el, COMPOSER_MAX_HEIGHT_PX);
    assert.equal(el.style.height, "80px");
    assert.equal(el.style.overflowY, "hidden");

    const tall = {
      style: { height: "", overflowY: "" },
      scrollHeight: 480,
    } as unknown as HTMLTextAreaElement;
    resizeComposerTextarea(tall, COMPOSER_MAX_HEIGHT_PX);
    assert.equal(tall.style.height, `${COMPOSER_MAX_HEIGHT_PX}px`);
    assert.equal(tall.style.overflowY, "auto");
  });

  it("uses Enter to send and Shift+Enter for newline in the composer", () => {
    const source = chatSource();
    assert.match(source, /event\.key === "Enter" && !event\.shiftKey/);
    assert.match(source, /event\.preventDefault\(\)/);
    assert.match(source, /sendQuestion\(draft\)/);
  });

  it("does not invent an assistant attachment upload pipeline", () => {
    const source = chatSource();
    assert.doesNotMatch(source, /type="file"/);
    assert.doesNotMatch(source, /FormData/);
    assert.doesNotMatch(source, /attachment/i);
  });
});
