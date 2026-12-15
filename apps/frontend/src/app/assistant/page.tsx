import type { Metadata } from "next";
import { AssistantChat } from "@/components/assistant/assistant-chat";
import { getNavItem } from "@/components/shell/nav-items";

const page = getNavItem("/assistant");

export const metadata: Metadata = {
  title: page.label,
  description: page.description,
};

export default function AssistantPage() {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8">
      <header className="flex max-w-2xl flex-col gap-2">
        <h1 className="text-h1 text-foreground">AI Assistant</h1>
        <p className="text-body-lg text-muted-foreground">
          Ask in plain language. Relay decides whether to search documents, query business data, or use both, then
          returns one evidence-backed answer.
        </p>
      </header>
      <AssistantChat />
    </div>
  );
}
