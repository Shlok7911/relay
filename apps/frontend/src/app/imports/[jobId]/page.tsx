import { redirect } from "next/navigation";
import { importEntryPath } from "@/lib/imports/plan";
import { loadImportJob } from "@/lib/imports/load";

export const instant = false;

export default async function ImportJobPage({ params }: { params: Promise<{ jobId: string }> }) {
  const { jobId } = await params;
  const job = await loadImportJob(jobId);
  redirect(importEntryPath(jobId, job.ok ? job.data.status : "received"));
}
