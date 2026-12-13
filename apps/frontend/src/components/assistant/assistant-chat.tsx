"use client";

import { useId, useState } from "react";
import { AssistantTranscript, type ChatMessage } from "@/components/assistant/assistant-transcript";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { readRelayFailure } from "@/lib/api/errors";
import { parseAnswer } from "@/lib/assistant/answer";

export function AssistantChat() {
  const inputId = useId();
  const [draft, setDraft] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [busy, setBusy] = useState(false);

  async function send() {
    const question = draft.trim();
    if (!question || busy) return;
    const userId = crypto.randomUUID();
    setMessages((current) => [...current, { id: userId, role: "user", text: question }]);
    setDraft("");
    setBusy(true);
    try {
      const response = await fetch("/api/relay/assistant/questions", {
        method: "POST",
        headers: { "content-type": "application/json", accept: "application/json" },
        body: JSON.stringify({ question }),
      });
      if (!response.ok) {
        const failure = await readRelayFailure(response);
        setMessages((current) => [...current, { id: crypto.randomUUID(), role: "error", message: failure.message }]);
        return;
      }
      const result = parseAnswer(await response.json());
      if (!result) {
        setMessages((current) => [
          ...current,
          { id: crypto.randomUUID(), role: "error", message: "The assistant response was not recognised." },
        ]);
        return;
      }
      setMessages((current) => [...current, { id: crypto.randomUUID(), role: "assistant", result }]);
    } catch {
      setMessages((current) => [
        ...current,
        { id: crypto.randomUUID(), role: "error", message: "The workspace service could not be reached." },
      ]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <AssistantTranscript messages={messages} />
      {busy ? <p className="text-body text-muted-foreground">Looking through your documents…</p> : null}
      <form
        className="flex flex-col gap-3"
        onSubmit={(event) => {
          event.preventDefault();
          void send();
        }}
      >
        <label htmlFor={inputId} className="text-body-sm text-muted-foreground">
          Question
        </label>
        <textarea
          id={inputId}
          value={draft}
          rows={3}
          disabled={busy}
          placeholder="Ask about a policy or vendor document"
          className="rounded-xl border border-input bg-surface px-3 py-3 text-body text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void send();
            }
          }}
        />
        <div>
          <button
            type="submit"
            className={`${primaryActionClass} disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground`}
            disabled={busy || !draft.trim()}
          >
            {busy ? "Sending…" : "Send"}
          </button>
        </div>
      </form>
    </div>
  );
}
