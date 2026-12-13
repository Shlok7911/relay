import type { Metadata } from "next";
import { PreviewReview } from "@/components/imports/preview-review";
import { SheetLoadError } from "@/components/imports/sheet-load-error";
import { loadErrorTitle } from "@/lib/imports/failure";
import { loadImportIssues, loadImportJob, loadImportSheets, loadPreviewPage } from "@/lib/imports/load";
import { parsePreviewQuery, type PreviewQueryInput } from "@/lib/imports/plan";

export const instant = false;

export const metadata: Metadata = {
  title: "Review import",
};

export default async function PreviewPage({
  params,
  searchParams,
}: {
  params: Promise<{ jobId: string }>;
  searchParams: Promise<PreviewQueryInput>;
}) {
  const [{ jobId }, rawQuery] = await Promise.all([params, searchParams]);
  const query = parsePreviewQuery(rawQuery);
  const job = await loadImportJob(jobId);
  if (!job.ok) {
    return <SheetLoadError title={loadErrorTitle(job, "Preview could not be loaded")} message={job.message} />;
  }
  const [preview, issues, sheets] = await Promise.all([
    loadPreviewPage(jobId, query),
    loadImportIssues(jobId),
    loadImportSheets(jobId),
  ]);
  const previewKey = preview.ok
    ? `${preview.data.content_hash}:${preview.data.offset}:${preview.data.limit}:${query.sheet}:${query.outcome}`
    : `missing:${preview.code}`;

  return (
    <PreviewReview
      key={previewKey}
      job={job.data}
      query={query}
      preview={preview}
      issues={issues}
      sheetNames={sheets.ok ? sheets.data.sheets.map((sheet) => sheet.name) : []}
    />
  );
}
