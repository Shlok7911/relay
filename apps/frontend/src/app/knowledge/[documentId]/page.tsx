import type { Metadata } from "next";
import { DocumentReader } from "@/components/knowledge/document-reader";
import { loadDocument } from "@/lib/knowledge/load";

export const instant = false;

export const metadata: Metadata = {
  title: "Knowledge",
};

export default async function KnowledgeDocumentPage({
  params,
}: {
  params: Promise<{ documentId: string }>;
}) {
  const { documentId } = await params;
  const loaded = await loadDocument(documentId);
  return <DocumentReader document={loaded.document} chunks={loaded.chunks} error={loaded.error} />;
}
