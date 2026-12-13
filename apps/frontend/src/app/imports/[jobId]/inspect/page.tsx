import type { Metadata } from "next";
import { SheetInspector } from "@/components/imports/sheet-inspector";
import { SheetLoadError } from "@/components/imports/sheet-load-error";
import { loadImportSheets } from "@/lib/imports/load";

export const instant = false;

export const metadata: Metadata = {
  title: "Inspect import",
};

export default async function InspectPage({ params }: { params: Promise<{ jobId: string }> }) {
  const { jobId } = await params;
  const sheets = await loadImportSheets(jobId);
  if (!sheets.ok) {
    return <SheetLoadError message={sheets.message} />;
  }
  return <SheetInspector jobId={jobId} sheets={sheets.data.sheets} />;
}
