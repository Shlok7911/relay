"use client";

import { FileSpreadsheet, Upload, X } from "lucide-react";
import Link from "next/link";
import { useCallback, useId, useState } from "react";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { readRelayFailure } from "@/lib/api/errors";
import { cn } from "@/lib/cn";
import { FxCoveragePanel } from "@/components/data/fx-coverage";
import { HeadcountSourceControl } from "@/components/data/headcount-source";
import { ReportingCurrencyControl } from "@/components/data/reporting-currency";
import { formatDatasetLabel } from "@/lib/data/dataset-labels";
import { datasetStatusLabel, parseDatasetList, parseDatasetSummary, type DatasetSummary } from "@/lib/data/parse";
import { validateDatasetFile } from "@/lib/data/validate-file";
import { formatBytes } from "@/lib/imports/format";
import { formatTimestamp } from "@/lib/overview/format";

const TONE = {
  ready: "border-success-border bg-success-background text-success",
  failed: "border-danger-border bg-danger-background text-danger",
  processing: "border-info-border bg-info-background text-info",
} as const;

export function DatasetLibrary({
  initialDatasets,
  initialError,
}: {
  initialDatasets: DatasetSummary[];
  initialError: string | null;
}) {
  const inputId = useId();
  const [datasets, setDatasets] = useState(initialDatasets);
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState(initialError);
  const [dragOver, setDragOver] = useState(false);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    const response = await fetch("/api/relay/datasets", { cache: "no-store" });
    if (!response.ok) {
      const failure = await readRelayFailure(response);
      setError(failure.message);
      setDatasets([]);
      return;
    }
    const parsed = parseDatasetList(await response.json());
    if (!parsed) {
      setError("The dataset list could not be read.");
      setDatasets([]);
      return;
    }
    setError(null);
    setDatasets(parsed);
  }, []);

  function choose(next: File | null) {
    if (!next) {
      setFile(null);
      return;
    }
    const problem = validateDatasetFile(next);
    setFile(problem ? null : next);
    setError(problem);
  }

  async function upload() {
    if (!file || busy) return;
    const problem = validateDatasetFile(file);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    const body = new FormData();
    body.append("file", file, file.name);
    try {
      const response = await fetch("/api/relay/datasets", { method: "POST", body });
      if (!response.ok) {
        const failure = await readRelayFailure(response);
        setError(failure.message);
        return;
      }
      const created = parseDatasetSummary(await response.json());
      if (!created) {
        setError("The upload response was not recognised.");
        return;
      }
      if (created.status === "failed" && created.error_detail) setError(created.error_detail);
      setFile(null);
      await refresh();
    } catch {
      setError("The workspace service could not be reached.");
    } finally {
      setBusy(false);
    }
  }

  async function remove(dataset: DatasetSummary) {
    if (!window.confirm(`Delete ${dataset.name}?`)) return;
    setError(null);
    const response = await fetch(`/api/relay/datasets/${dataset.id}`, { method: "DELETE" });
    if (!response.ok && response.status !== 204) {
      const failure = await readRelayFailure(response);
      setError(failure.message);
      return;
    }
    await refresh();
  }

  return (
    <div className="flex flex-col gap-8">
      {error ? (
        <p role="alert" className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
          {error}
        </p>
      ) : null}
      <section aria-labelledby="upload-dataset" className="flex flex-col gap-4">
        <h2 id="upload-dataset" className="text-h4 text-foreground">
          Upload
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
          <p className="text-body text-foreground">Drop a CSV or Excel workbook</p>
          <p className="text-body-sm text-muted-foreground">Up to 25 MB. Every sheet is kept and profiled.</p>
          <input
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
          <label htmlFor={inputId} className={secondaryActionClass}>
            Choose file
          </label>
        </div>
        {file ? (
          <div className="flex items-center gap-3 rounded-xl border border-card-border bg-card px-4 py-3 shadow-sm">
            <FileSpreadsheet className="size-5 shrink-0 text-accent-foreground" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <p className="truncate text-body text-foreground">{file.name}</p>
              <p className="text-body-sm text-muted-foreground">{formatBytes(file.size)}</p>
            </div>
            <button
              type="button"
              className="inline-flex size-10 items-center justify-center rounded-lg hover:bg-muted"
              aria-label="Remove file"
              onClick={() => choose(null)}
            >
              <X className="size-4" aria-hidden="true" />
            </button>
          </div>
        ) : null}
        <div>
          <button
            type="button"
            className={`${primaryActionClass} disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground`}
            disabled={!file || busy}
            onClick={() => void upload()}
          >
            {busy ? "Processing…" : "Upload"}
          </button>
        </div>
      </section>
      <HeadcountSourceControl datasets={datasets} />
      <ReportingCurrencyControl />
      <FxCoveragePanel />
      <DatasetList datasets={datasets} onDelete={(dataset) => void remove(dataset)} />
    </div>
  );
}

export function DatasetList({
  datasets,
  onDelete,
}: {
  datasets: DatasetSummary[] | null;
  onDelete?: (dataset: DatasetSummary) => void;
}) {
  return (
    <section aria-labelledby="dataset-library" className="rounded-xl border border-card-border bg-card shadow-sm">
      <div className="border-b border-border px-5 py-4">
        <h2 id="dataset-library" className="text-h4 text-card-foreground">
          Datasets
        </h2>
      </div>
      {datasets === null ? (
        <p className="px-5 py-8 text-body text-muted-foreground">Loading datasets…</p>
      ) : datasets.length === 0 ? (
        <p className="px-5 py-8 text-body text-muted-foreground">No datasets yet. Upload a CSV or Excel file.</p>
      ) : (
        <ul className="divide-y divide-border">
          {datasets.map((dataset) => (
            <li key={dataset.id} className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-start">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Link
                    href={`/data/${dataset.id}`}
                    className="truncate text-body text-link no-underline hover:underline"
                    title={dataset.name}
                  >
                    {formatDatasetLabel(dataset.name)}
                  </Link>
                  <DatasetStatus status={dataset.status} />
                </div>
                <p className="mt-1 text-caption text-muted-foreground" suppressHydrationWarning>
                  {dataset.filename} · v{dataset.version_number} · {formatTimestamp(dataset.uploaded_at)} ·{" "}
                  {dataset.sheet_count} {dataset.sheet_count === 1 ? "sheet" : "sheets"} · {dataset.row_count.toLocaleString("en")}{" "}
                  {dataset.row_count === 1 ? "row" : "rows"}
                  {dataset.error_count > 0 ? ` · ${dataset.error_count} errors` : ""}
                  {dataset.warning_count > 0 ? ` · ${dataset.warning_count} warnings` : ""}
                </p>
                {dataset.error_detail ? <p className="mt-2 text-body-sm text-danger">{dataset.error_detail}</p> : null}
              </div>
              {onDelete ? (
                <button type="button" className="text-body-sm text-danger" onClick={() => onDelete(dataset)}>
                  Delete
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function DatasetStatus({ status }: { status: string }) {
  const tone = status === "ready" || status === "failed" ? TONE[status] : TONE.processing;
  return (
    <span className={cn("inline-flex items-center rounded-md border px-2 py-0.5 text-caption", tone)}>
      {datasetStatusLabel(status)}
    </span>
  );
}
