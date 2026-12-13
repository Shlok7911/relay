import { mappingMode } from "@/lib/imports/mapping";
import type { WorkflowGates } from "@/lib/imports/plan";
import type { ImportJob } from "@/lib/imports/types";

export type ImportStepId = "inspect" | "map" | "relationships" | "preview" | "commit";

export type ImportStepModel = {
  id: ImportStepId;
  label: string;
  href: string | null;
  current: boolean;
  done: boolean;
};

export function importSteps(job: ImportJob, gates: WorkflowGates, pathname: string): ImportStepModel[] {
  const mode = mappingMode(job.status);
  const onInspect = pathname === `/imports/${job.id}` || pathname === `/imports/${job.id}/inspect`;
  const onMap = pathname === `/imports/${job.id}/mapping`;
  const onRelationships = pathname === `/imports/${job.id}/relationships`;
  const onPreview = pathname === `/imports/${job.id}/preview`;
  const onResult = pathname === `/imports/${job.id}/result`;
  const mappingReached = onMap || mode === "confirmed" || mode === "locked";
  const relationshipsReady = mode === "confirmed" || mode === "locked";
  const previewHref = gates.relationshipsResolved ? `/imports/${job.id}/preview` : null;
  const commitHref =
    job.status === "committed" || job.status === "committing"
      ? `/imports/${job.id}/result`
      : job.status === "confirmed" && gates.previewExists && gates.readyToCommit
        ? `/imports/${job.id}/result`
        : null;

  return [
    { id: "inspect", label: "Inspect", href: `/imports/${job.id}/inspect`, current: onInspect, done: mappingReached },
    { id: "map", label: "Map", href: `/imports/${job.id}/mapping`, current: onMap, done: mode === "confirmed" || mode === "locked" },
    {
      id: "relationships",
      label: "Relationships",
      href: relationshipsReady ? `/imports/${job.id}/relationships` : null,
      current: onRelationships,
      done: gates.relationshipsResolved && (gates.previewExists || mode === "locked"),
    },
    {
      id: "preview",
      label: "Preview",
      href: previewHref,
      current: onPreview,
      done: mode === "locked" || (gates.readyToCommit && onResult),
    },
    {
      id: "commit",
      label: "Commit",
      href: commitHref,
      current: onResult,
      done: job.status === "committed",
    },
  ];
}
