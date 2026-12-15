"use client";

import { FileSpreadsheet, Upload, X } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import { LegacyImportsNotice } from "@/components/imports/legacy-imports-notice";
import { importsPageClass } from "@/components/imports/imports-layout";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { detailFromBody } from "@/lib/api/errors";
import { rememberImportCreated } from "@/lib/imports/created-store";
import { formatBytes } from "@/lib/imports/format";
import { parseImportCreated } from "@/lib/imports/parse";
import type { MappingProfile } from "@/lib/imports/types";
import { validateUploadFile } from "@/lib/imports/validate-file";
import { cn } from "@/lib/cn";

type Phase = "idle" | "upload" | "check";

export function UploadForm({
  profiles,
  profilesMessage,
  configurationMessage,
}: {
  profiles: MappingProfile[];
  profilesMessage: string | null;
  configurationMessage: string | null;
}) {
  const router = useRouter();
  const inputId = useId();
  const profileId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const requestRef = useRef<XMLHttpRequest | null>(null);
  const sendingRef = useRef(false);
  const [file, setFile] = useState<File | null>(null);
  const [profile, setProfile] = useState("");
  const [error, setError] = useState<string | null>(configurationMessage);
  const [dragOver, setDragOver] = useState(false);
  const [phase, setPhase] = useState<Phase>("idle");
  const [progress, setProgress] = useState<{ loaded: number; total: number } | null>(null);
  const busy = phase !== "idle";

  useEffect(() => () => requestRef.current?.abort(), []);

  function choose(next: File | null) {
    if (!next) {
      setFile(null);
      setError(configurationMessage);
      return;
    }
    const problem = validateUploadFile(next);
    setFile(problem ? null : next);
    setError(problem ?? configurationMessage);
  }

  function submit() {
    if (!file || busy || sendingRef.current || configurationMessage) return;
    sendingRef.current = true;
    const problem = validateUploadFile(file);
    if (problem) {
      sendingRef.current = false;
      setError(problem);
      return;
    }
    const body = new FormData();
    body.append("file", file, file.name);
    if (profile) body.append("profile_id", profile);
    const xhr = new XMLHttpRequest();
    requestRef.current = xhr;
    setPhase("upload");
    setProgress(null);
    setError(null);
    xhr.open("POST", "/api/relay/imports");
    xhr.upload.onprogress = (event) => {
      if (!event.lengthComputable) return;
      setProgress({ loaded: event.loaded, total: event.total });
    };
    xhr.upload.onload = () => setPhase("check");
    xhr.onabort = () => {
      sendingRef.current = false;
    };
    xhr.onerror = () => {
      sendingRef.current = false;
      setPhase("idle");
      setError("The workspace service could not be reached.");
    };
    xhr.onload = () => {
      let payload: unknown = null;
      try {
        payload = JSON.parse(xhr.responseText) as unknown;
      } catch {
        payload = null;
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        sendingRef.current = false;
        setPhase("idle");
        setError(detailFromBody(payload)?.message ?? "The file could not be imported.");
        return;
      }
      const created = parseImportCreated(payload);
      if (!created) {
        sendingRef.current = false;
        setPhase("idle");
        setError("The import response was not recognised.");
        return;
      }
      rememberImportCreated(created);
      router.push(
        created.status === "confirmed"
          ? `/imports/${created.job_id}/relationships`
          : `/imports/${created.job_id}/inspect`,
      );
    };
    xhr.send(body);
  }

  return (
    <form
      className={importsPageClass}
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <LegacyImportsNotice />
      <header className="flex max-w-2xl flex-col gap-2">
        <h1 className="text-h1 text-foreground">New import</h1>
        <p className="text-body-lg text-muted-foreground">
          Choose a CSV or XLSX file. Relay parses and classifies it when you upload. Nothing is committed yet.
        </p>
      </header>

      {error ? (
        <p role="alert" className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
          {error}
        </p>
      ) : null}
      {profilesMessage ? (
        <p role="status" className="rounded-xl border border-warning-border bg-warning-subtle px-4 py-3 text-body text-foreground">
          {profilesMessage}
        </p>
      ) : null}

      <section aria-labelledby="upload-file-heading" className="flex flex-col gap-4">
        <h2 id="upload-file-heading" className="text-h4 text-foreground">
          File
        </h2>
        <div
          className={cn(
            "flex flex-col items-center gap-3 rounded-xl border border-dashed border-border-strong bg-surface-sunken px-6 py-10 text-center",
            dragOver && "border-primary bg-accent",
          )}
          onDragEnter={(event) => {
            event.preventDefault();
            setDragOver(true);
          }}
          onDragOver={(event) => {
            event.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(event) => {
            event.preventDefault();
            setDragOver(false);
            if (busy) return;
            choose(event.dataTransfer.files.item(0));
          }}
        >
          <Upload className="size-6 text-accent-foreground" aria-hidden="true" />
          <p className="text-body text-foreground">Drop a CSV or XLSX file here</p>
          <p className="text-body-sm text-muted-foreground">Up to 25 MB. One extension only. Legacy .xls and .xlsm files are not accepted.</p>
          <input
            ref={inputRef}
            id={inputId}
            className="sr-only"
            type="file"
            accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            disabled={busy}
            onChange={(event) => {
              choose(event.target.files?.item(0) ?? null);
              event.target.value = "";
            }}
          />
          <label
            htmlFor={inputId}
            className="inline-flex h-10 cursor-pointer items-center justify-center rounded-lg border border-input bg-surface px-4 text-body text-foreground"
          >
            Choose file
          </label>
        </div>
        {file ? (
          <div className="flex items-center gap-3 rounded-xl border border-card-border bg-card px-4 py-3 shadow-sm">
            <FileSpreadsheet className="size-5 shrink-0 text-accent-foreground" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <p className="truncate text-body text-foreground" title={file.name}>
                {file.name}
              </p>
              <p className="text-body-sm text-muted-foreground">{formatBytes(file.size)}</p>
            </div>
            <button
              type="button"
              className="text-body-sm text-link"
              disabled={busy}
              onClick={() => inputRef.current?.click()}
            >
              Replace
            </button>
            <button
              type="button"
              className="inline-flex size-10 items-center justify-center rounded-lg text-foreground hover:bg-muted"
              aria-label="Remove file"
              disabled={busy}
              onClick={() => choose(null)}
            >
              <X className="size-4" aria-hidden="true" />
            </button>
          </div>
        ) : null}
      </section>

      <section aria-labelledby="upload-profile-heading" className="flex max-w-xl flex-col gap-2">
        <h2 id="upload-profile-heading" className="text-h4 text-foreground">
          Saved mapping profile
        </h2>
        <label className="text-body-sm text-muted-foreground" htmlFor={profileId}>
          Optional. Leave this unset to upload without a profile.
        </label>
        <select
          id={profileId}
          className="h-10 rounded-lg border border-input bg-surface px-3 text-body text-foreground"
          value={profile}
          disabled={busy || profiles.length === 0}
          onChange={(event) => setProfile(event.target.value)}
        >
          <option value="">No saved profile</option>
          {profiles.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name} · version {item.version}
              {item.current ? " · current" : ""}
            </option>
          ))}
        </select>
        {profiles.length === 0 && !profilesMessage && !configurationMessage ? (
          <p className="text-body-sm text-muted-foreground">This workspace has no saved profiles.</p>
        ) : null}
      </section>

      {busy ? (
        <div role="status" aria-live="polite" className="flex flex-col gap-2">
          <p className="text-body text-foreground">
            {phase === "check"
              ? "Checking the file…"
              : progress
                ? `Uploading ${formatBytes(progress.loaded)} of ${formatBytes(progress.total)}`
                : "Uploading…"}
          </p>
          <progress
            className="h-2 w-full overflow-hidden rounded-full [&::-moz-progress-bar]:bg-primary [&::-webkit-progress-bar]:bg-muted [&::-webkit-progress-value]:bg-primary"
            {...(phase === "upload" && progress ? { value: progress.loaded, max: progress.total } : {})}
          />
        </div>
      ) : null}

      <div>
        <button
          type="submit"
          className={`${primaryActionClass} disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground`}
          disabled={!file || busy || Boolean(configurationMessage)}
        >
          Upload
        </button>
      </div>
    </form>
  );
}
