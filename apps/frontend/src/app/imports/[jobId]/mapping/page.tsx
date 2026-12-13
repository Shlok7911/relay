import type { Metadata } from "next";
import { MappingWorkspace } from "@/components/imports/mapping-workspace";
import { SheetLoadError } from "@/components/imports/sheet-load-error";
import type { AssistSnapshot } from "@/lib/imports/assist";
import { loadErrorTitle } from "@/lib/imports/failure";
import { loadImportJob, loadImportSheets, loadImportSuggestions, loadMappingAssist, loadMappingProfiles } from "@/lib/imports/load";
import { mappingMode } from "@/lib/imports/mapping";
import type { MappingProfile, SheetView, SuggestionList } from "@/lib/imports/types";

export const instant = false;

export const metadata: Metadata = {
  title: "Map import",
};

export default async function MappingPage({
  params,
  searchParams,
}: {
  params: Promise<{ jobId: string }>;
  searchParams: Promise<{ sheet?: string | string[] }>;
}) {
  const [{ jobId }, query] = await Promise.all([params, searchParams]);
  const requested = Array.isArray(query.sheet) ? query.sheet[0] : (query.sheet ?? null);
  const [job, profilesResult] = await Promise.all([loadImportJob(jobId), loadMappingProfiles()]);
  if (!job.ok) {
    return <SheetLoadError title={loadErrorTitle(job, "Mapping could not be loaded")} message={job.message} />;
  }

  const profiles: MappingProfile[] = profilesResult.ok ? profilesResult.data.filter((profile) => profile.current) : [];
  let sheets: SheetView[] = [];
  let suggestions: SuggestionList | null = null;
  let initialAssist: AssistSnapshot = { phase: "absent" };
  if (mappingMode(job.data.status) === "edit") {
    const [sheetResult, suggestionResult, assistResult] = await Promise.all([
      loadImportSheets(jobId),
      loadImportSuggestions(jobId),
      loadMappingAssist(jobId),
    ]);
    initialAssist = assistResult;
    if (!sheetResult.ok) {
      return <SheetLoadError title={loadErrorTitle(sheetResult, "Sheets could not be loaded")} message={sheetResult.message} />;
    }
    if (!suggestionResult.ok) {
      return (
        <SheetLoadError
          title={loadErrorTitle(suggestionResult, "Suggestions could not be loaded")}
          message={suggestionResult.message}
        />
      );
    }
    sheets = sheetResult.data.sheets;
    suggestions = suggestionResult.data;
  }

  return (
    <MappingWorkspace
      key={job.data.id}
      job={job.data}
      sheets={sheets}
      suggestions={suggestions}
      initialAssist={initialAssist}
      initialSheet={requested}
      profiles={profiles}
    />
  );
}
