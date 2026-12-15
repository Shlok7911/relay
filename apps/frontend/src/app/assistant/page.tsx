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
    <div className="-mx-4 -my-6 flex h-[calc(100dvh-var(--header-height))] flex-col lg:-mx-8 lg:-my-8">
      <AssistantChat />
    </div>
  );
}
