"use client";

import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { Send } from "lucide-react";
import { AssistantTranscript, type ChatMessage } from "@/components/assistant/assistant-transcript";
import {
  selectedSourceFromCitation,
  SourceViewer,
  type SelectedSource,
} from "@/components/assistant/source-viewer";
import type { Citation } from "@/lib/assistant/answer";
import {
  submitUnifiedQuery,
  type ConversationContext,
} from "@/lib/assistant/query";

export const ASSISTANT_COLUMN_CLASS = "mx-auto w-full max-w-[50rem]";
export const COMPOSER_MAX_HEIGHT_PX = 200;

export const EXAMPLE_PROMPTS = [
  "What does our leave policy say?",
  "Show expenditure by quarter.",
  "Which vendors have the highest recorded spend?",
  "How are purchase orders connected to invoices?",
] as const;

export function AssistantLoadingStatus({ step }: { step: number }) {
  const dots = ".".repeat((step % 3) + 1);
  return (
    <p className="text-body text-muted-foreground" aria-live="polite">
      Thinking{dots}
    </p>
  );
}

export function resizeComposerTextarea(el: HTMLTextAreaElement, maxHeightPx = COMPOSER_MAX_HEIGHT_PX) {
  el.style.height = "0px";
  const next = Math.min(el.scrollHeight, maxHeightPx);
  el.style.height = `${next}px`;
  el.style.overflowY = el.scrollHeight > maxHeightPx ? "auto" : "hidden";
}

export function AssistantEmptyState({ onSelect }: { onSelect: (prompt: string) => void }) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-6 px-2 py-10 text-center">
      <div className="flex flex-col gap-2">
        <h2 className="text-h3 text-foreground">What would you like to know?</h2>
        <p className="text-body text-muted-foreground">Ask about policies, spend, or how records relate.</p>
      </div>
      <ul className="flex w-full max-w-lg flex-col gap-2 sm:grid sm:grid-cols-2">
        {EXAMPLE_PROMPTS.map((prompt) => (
          <li key={prompt}>
            <button
              type="button"
              onClick={() => onSelect(prompt)}
              className="w-full rounded-xl border border-border bg-surface px-3 py-3 text-left text-body-sm text-foreground transition-colors hover:bg-surface-secondary"
            >
              {prompt}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function AssistantChat() {
  const inputId = useId();
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const stickToBottomRef = useRef(true);
  const [draft, setDraft] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [busy, setBusy] = useState(false);
  const [loadingStep, setLoadingStep] = useState(0);
  const [conversationContext, setConversationContext] = useState<ConversationContext | null>(null);
  const [selectedSource, setSelectedSource] = useState<SelectedSource | null>(null);

  useEffect(() => {
    if (!busy) return;
    const timer = window.setInterval(() => {
      setLoadingStep((current) => current + 1);
    }, 450);
    return () => window.clearInterval(timer);
  }, [busy]);

  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (el) resizeComposerTextarea(el);
  }, [draft]);

  useEffect(() => {
    if (!stickToBottomRef.current) return;
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [messages, busy, loadingStep]);

  const priorUserQuestions = messages
    .filter((message): message is Extract<ChatMessage, { role: "user" }> => message.role === "user")
    .map((message) => message.text);

  async function sendQuestion(questionText: string, contextOverride?: ConversationContext | null) {
    const question = questionText.trim();
    if (!question || busy) return;
    const context = contextOverride === undefined ? conversationContext : contextOverride;
    const userId = crypto.randomUUID();
    stickToBottomRef.current = true;
    setMessages((current) => [...current, { id: userId, role: "user", text: question }]);
    setDraft("");
    setLoadingStep(0);
    setBusy(true);
    const outcome = await submitUnifiedQuery(question, context);
    if (!outcome.ok) {
      setMessages((current) => [
        ...current,
        { id: crypto.randomUUID(), role: "error", message: outcome.failure.message, retryQuestion: question },
      ]);
      setBusy(false);
      return;
    }
    setConversationContext(outcome.result.conversation_context);
    setMessages((current) => [...current, { id: crypto.randomUUID(), role: "unified", result: outcome.result }]);
    setBusy(false);
  }

  function openCitation(citation: Citation) {
    setSelectedSource(selectedSourceFromCitation(citation));
  }

  function onScroll() {
    const el = scrollRef.current;
    if (!el) return;
    stickToBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 96;
  }

  const canSend = Boolean(draft.trim()) && !busy;
  const isEmpty = messages.length === 0 && !busy;

  return (
    <div className={`flex h-full min-h-0 w-full gap-0 ${selectedSource ? "flex-col lg:flex-row lg:items-stretch" : "flex-col"}`}>
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <div ref={scrollRef} onScroll={onScroll} className="min-h-0 flex-1 overflow-y-auto">
          <div className={`${ASSISTANT_COLUMN_CLASS} flex min-h-full flex-col px-4 pt-6 pb-4`}>
            {isEmpty ? (
              <AssistantEmptyState
                onSelect={(prompt) => {
                  void sendQuestion(prompt);
                }}
              />
            ) : (
              <>
                <AssistantTranscript
                  messages={messages}
                  priorUserQuestions={priorUserQuestions}
                  onCitationSelect={openCitation}
                  onUnifiedClarification={(option) => {
                    void sendQuestion(option);
                  }}
                  onRetry={(question) => {
                    void sendQuestion(question);
                  }}
                />
                {busy ? (
                  <div className="mt-4">
                    <AssistantLoadingStatus step={loadingStep} />
                  </div>
                ) : null}
              </>
            )}
            <div ref={bottomRef} />
          </div>
        </div>

        <div className="shrink-0 bg-gradient-to-t from-background via-background to-transparent pt-2">
          <form
            className={`${ASSISTANT_COLUMN_CLASS} px-4 pb-4 pt-1`}
            onSubmit={(event) => {
              event.preventDefault();
              void sendQuestion(draft);
            }}
          >
            <div className="flex items-end gap-2 rounded-3xl border border-border/80 bg-surface px-3 py-2 shadow-md">
              <textarea
                ref={textareaRef}
                id={inputId}
                value={draft}
                rows={1}
                placeholder="Ask Relay…"
                aria-label="Ask Relay…"
                className="composer-field max-h-[200px] min-h-[2.25rem] flex-1 resize-none select-text bg-transparent py-2 text-body text-foreground outline-none focus:!outline-none focus-visible:!outline-none focus-visible:!outline-offset-0"
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    void sendQuestion(draft);
                  }
                }}
              />
              <button
                type="submit"
                aria-label="Send"
                disabled={!canSend}
                className="mb-0.5 inline-flex size-9 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground transition-colors hover:bg-primary-hover disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground"
              >
                <Send className="size-4" aria-hidden="true" />
              </button>
            </div>
          </form>
        </div>
      </div>

      {selectedSource ? (
        <SourceViewer selection={selectedSource} onClose={() => setSelectedSource(null)} />
      ) : null}
    </div>
  );
}
