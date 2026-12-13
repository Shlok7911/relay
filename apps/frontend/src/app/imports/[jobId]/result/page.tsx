import type { Metadata } from "next";
import { CommitReview } from "@/components/imports/commit-review";
import { SheetLoadError } from "@/components/imports/sheet-load-error";
import { loadErrorTitle } from "@/lib/imports/failure";
import { loadCommitSummary, loadImportIssues, loadImportJob, loadPreviewPage } from "@/lib/imports/load";
import { defaultPreviewQuery, resultLoadPlan } from "@/lib/imports/plan";

export const instant = false;

export const metadata: Metadata = {
  title: "Commit import",
};

export default async function ResultPage({ params }: { params: Promise<{ jobId: string }> }) {
  const { jobId } = await params;
  const job = await loadImportJob(jobId);
  if (!job.ok) {
    return <SheetLoadError title={loadErrorTitle(job, "Commit could not be loaded")} message={job.message} />;
  }
  if (resultLoadPlan(job.data.status) === "commit-get") {
    const committed = await loadCommitSummary(jobId);
    return <CommitReview job={job.data} preview={null} issues={null} committed={committed} />;
  }
  const [preview, issues] = await Promise.all([
    loadPreviewPage(jobId, defaultPreviewQuery()),
    loadImportIssues(jobId),
  ]);
  return <CommitReview job={job.data} preview={preview} issues={issues} committed={null} />;
}
