"use client";

import { useEffect, useId, useState } from "react";
import { AssistantTranscript, type ChatMessage } from "@/components/assistant/assistant-transcript";
import { primaryActionClass } from "@/components/overview/overview-layout";
import {
  submitUnifiedQuery,
  type ConversationContext,
} from "@/lib/assistant/query";

const LOADING_STEPS = [
  "Understanding your question…",
  "Finding relevant evidence…",
  "Preparing your answer…",
];

export function AssistantLoadingStatus({ step }: { step: number }) {
  return <p className="text-body text-muted-foreground">{LOADING_STEPS[step % LOADING_STEPS.length]}</p>;
}

export function AssistantChat() {
  const inputId = useId();
  const [draft, setDraft] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [busy, setBusy] = useState(false);
  const [loadingStep, setLoadingStep] = useState(0);
  const [conversationContext, setConversationContext] = useState<ConversationContext | null>(null);

  useEffect(() => {
    if (!busy) return;
    const timer = window.setInterval(() => {
      setLoadingStep((current) => current + 1);
    }, 1600);
    return () => window.clearInterval(timer);
  }, [busy]);

  async function sendQuestion(questionText: string, contextOverride?: ConversationContext | null) {
    const question = questionText.trim();
    if (!question || busy) return;
    const context = contextOverride === undefined ? conversationContext : contextOverride;
    const userId = crypto.randomUUID();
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

  return (
    <div className="flex flex-col gap-6">
      <AssistantTranscript
        messages={messages}
        onUnifiedClarification={(option) => {
          void sendQuestion(option);
        }}
        onRetry={(question) => {
          void sendQuestion(question);
        }}
      />

      {busy ? <AssistantLoadingStatus step={loadingStep} /> : null}

      <form
        className="flex flex-col gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          void sendQuestion(draft);
        }}
      >
        <label htmlFor={inputId} className="text-body-sm text-muted-foreground">
          Ask Relay
        </label>
        <textarea
          id={inputId}
          value={draft}
          rows={3}
          disabled={busy}
          placeholder="Ask about a policy, expenditure, budget, or how recorded activity compares with documented rules"
          className="rounded-xl border border-input bg-surface px-3 py-3 text-body text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void sendQuestion(draft);
            }
          }}
        />
        <div>
          <button
            type="submit"
            className={`${primaryActionClass} disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground`}
            disabled={busy || !draft.trim()}
          >
            {busy ? "Working…" : "Send"}
          </button>
        </div>
      </form>
    </div>
  );
}
