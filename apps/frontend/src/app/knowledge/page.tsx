import type { Metadata } from "next";
import { DocumentLibrary } from "@/components/knowledge/document-library";
import { overviewPageClass } from "@/components/overview/overview-layout";
import { getNavItem } from "@/components/shell/nav-items";
import { loadDocuments } from "@/lib/knowledge/load";

const page = getNavItem("/knowledge");

export const instant = false;

export const metadata: Metadata = {
  title: page.label,
  description: page.description,
};

export default async function KnowledgePage() {
  const loaded = await loadDocuments();
  return (
    <div className={overviewPageClass}>
      <header className="flex max-w-2xl flex-col gap-2">
        <h1 className="text-h1 text-foreground">Knowledge</h1>
        <p className="text-body-lg text-muted-foreground">{page.description}</p>
      </header>
      <DocumentLibrary initialDocuments={loaded.documents} initialError={loaded.error} />
    </div>
  );
}
