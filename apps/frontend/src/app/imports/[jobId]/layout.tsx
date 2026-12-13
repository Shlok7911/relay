import type { ReactNode } from "react";
import { ImportJobProvider } from "@/components/imports/job-context";
import { JobShell } from "@/components/imports/job-shell";
import { JobUnavailable } from "@/components/imports/job-unavailable";
import { importFailurePresentation } from "@/lib/imports/failure";
import { loadImportJob, loadWorkflowGates } from "@/lib/imports/load";

export const instant = false;

export default async function ImportJobLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ jobId: string }>;
}) {
  const { jobId } = await params;
  const job = await loadImportJob(jobId);
  if (!job.ok) {
    const presentation = importFailurePresentation(job);
    return (
      <JobUnavailable title={presentation.title} message={job.message} notFound={presentation.notFound} />
    );
  }
  const gates = await loadWorkflowGates(job.data.id, job.data.status);
  return (
    <ImportJobProvider job={job.data}>
      <JobShell job={job.data} gates={gates}>
        {children}
      </JobShell>
    </ImportJobProvider>
  );
}
