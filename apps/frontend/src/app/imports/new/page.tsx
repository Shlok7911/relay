import type { Metadata } from "next";
import { UploadForm } from "@/components/imports/upload-form";
import { loadMappingProfiles } from "@/lib/imports/load";

export const instant = false;

export const metadata: Metadata = {
  title: "New import",
  description: "Upload a CSV or XLSX file for inspection.",
};

export default async function NewImportPage() {
  const profiles = await loadMappingProfiles();
  const configurationMessage =
    !profiles.ok &&
    (profiles.code === "workspace_not_configured" ||
      profiles.code === "workspace_disabled" ||
      profiles.code === "workspace_invalid" ||
      profiles.code === "api_base_invalid")
      ? profiles.message
      : null;
  const profilesMessage = !profiles.ok && !configurationMessage ? profiles.message : null;

  return (
    <UploadForm
      profiles={profiles.ok ? profiles.data : []}
      profilesMessage={profilesMessage}
      configurationMessage={configurationMessage}
    />
  );
}
