import type { Metadata } from "next";
import { RelationshipCanvas } from "@/components/imports/relationship-canvas";
import { SheetLoadError } from "@/components/imports/sheet-load-error";
import { loadErrorTitle } from "@/lib/imports/failure";
import { loadImportJob, loadImportSheets, loadRelationshipDefinitions } from "@/lib/imports/load";

export const instant = false;

export const metadata: Metadata = {
  title: "Relationships",
};

export default async function RelationshipsPage({ params }: { params: Promise<{ jobId: string }> }) {
  const { jobId } = await params;
  const [job, sheets, definitions] = await Promise.all([
    loadImportJob(jobId),
    loadImportSheets(jobId),
    loadRelationshipDefinitions(jobId),
  ]);
  if (!job.ok) {
    return <SheetLoadError title={loadErrorTitle(job, "Relationships could not be loaded")} message={job.message} />;
  }
  if (!sheets.ok) {
    return <SheetLoadError title={loadErrorTitle(sheets, "Sheets could not be loaded")} message={sheets.message} />;
  }
  if (!definitions.ok) {
    return (
      <SheetLoadError title={loadErrorTitle(definitions, "Relationships could not be loaded")} message={definitions.message} />
    );
  }

  return (
    <RelationshipCanvas
      job={job.data}
      sheets={sheets.data.sheets.map((sheet) => ({
        name: sheet.name,
        classified_entity: sheet.classified_entity,
      }))}
      initialDefinitions={definitions.data}
    />
  );
}
