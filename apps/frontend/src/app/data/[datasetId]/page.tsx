import type { Metadata } from "next";
import { DatasetExplorer } from "@/components/data/dataset-explorer";
import { loadDatasetExplorer } from "@/lib/data/load";

export const instant = false;

export const metadata: Metadata = {
  title: "Data Explorer",
};

export default async function DatasetPage({
  params,
  searchParams,
}: {
  params: Promise<{ datasetId: string }>;
  searchParams: Promise<{ version?: string }>;
}) {
  const { datasetId } = await params;
  const query = await searchParams;
  const versionId = query.version && /^[0-9a-f-]{36}$/i.test(query.version) ? query.version : null;
  const loaded = await loadDatasetExplorer(datasetId, versionId);
  return (
    <DatasetExplorer
      dataset={loaded.dataset}
      schema={loaded.schema}
      issues={loaded.issues}
      preview={loaded.preview}
      error={loaded.error}
    />
  );
}
