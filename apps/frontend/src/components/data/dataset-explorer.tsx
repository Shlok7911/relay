"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { DatasetStatus } from "@/components/data/dataset-library";
import { readRelayFailure } from "@/lib/api/errors";
import { cn } from "@/lib/cn";
import {
  formatConfidence,
  formatRange,
  parseColumnCorrection,
  parseCurrencyMetadata,
  type CurrencyMetadata,
  parseIssueList,
  parseRecordPage,
  type DatasetColumn,
  type DatasetDetail,
  type DatasetIssue,
  type DatasetSchema,
  type DatasetTable,
  type RecordPage,
  type RoleOption,
} from "@/lib/data/parse";
import { formatDatasetLabel } from "@/lib/data/dataset-labels";
import { validateDatasetFile } from "@/lib/data/validate-file";
import { formatBytes } from "@/lib/imports/format";
import { formatTimestamp } from "@/lib/overview/format";

const PAGE_SIZE = 50;

export function DatasetExplorer({
  dataset,
  schema,
  issues: initialIssues,
  preview: initialPreview,
  error,
}: {
  dataset: DatasetDetail | null;
  schema: DatasetSchema | null;
  issues: DatasetIssue[];
  preview: RecordPage | null;
  error: string | null;
}) {
  if (error || !dataset || !schema) {
    return (
      <div className="mx-auto flex w-full max-w-3xl flex-col gap-4">
        <p role="alert" className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
          {error ?? "Dataset does not exist."}
        </p>
        <Link href="/data" className={secondaryActionClass}>
          Back to datasets
        </Link>
      </div>
    );
  }
  return (
    <ExplorerBody
      dataset={dataset}
      schema={schema}
      initialIssues={initialIssues}
      initialPreview={initialPreview}
    />
  );
}

function ExplorerBody({
  dataset,
  schema,
  initialIssues,
  initialPreview,
}: {
  dataset: DatasetDetail;
  schema: DatasetSchema;
  initialIssues: DatasetIssue[];
  initialPreview: RecordPage | null;
}) {
  const router = useRouter();
  const version = dataset.versions.find((item) => item.id === schema.version_id) ?? dataset.versions[0];
  const [tables, setTables] = useState(schema.tables);
  const [selectedId, setSelectedId] = useState(initialPreview?.table_id ?? tables[0]?.id ?? "");
  const [issues, setIssues] = useState(initialIssues);
  const [preview, setPreview] = useState(initialPreview);
  const [status, setStatus] = useState(version?.status ?? "processing");
  const [errorDetail, setErrorDetail] = useState(version?.error_detail ?? null);
  const [errorCount, setErrorCount] = useState(version?.error_count ?? 0);
  const [warningCount, setWarningCount] = useState(version?.warning_count ?? 0);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyColumn, setBusyColumn] = useState<string | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [uploadBusy, setUploadBusy] = useState(false);
  const [currency, setCurrency] = useState<CurrencyMetadata | null>(null);
  useEffect(() => {
    let cancelled = false;
    void fetch(`/api/relay/datasets/${dataset.id}/currency-metadata?version_id=${schema.version_id}`, {
      cache: "no-store",
    })
      .then(async (response) => {
        if (!response.ok || cancelled) return;
        const parsed = parseCurrencyMetadata(await response.json());
        if (parsed && !cancelled) setCurrency(parsed);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [dataset.id, schema.version_id]);
  const selected = tables.find((table) => table.id === selectedId) ?? tables[0] ?? null;
  const visibleIssues = useMemo(
    () => issues.filter((issue) => issue.table_id === null || issue.table_id === selected?.id),
    [issues, selected?.id],
  );

  async function loadPreview(tableId: string, offset: number) {
    setPreviewBusy(true);
    setNotice(null);
    try {
      const response = await fetch(
        `/api/relay/datasets/${dataset.id}/records?version_id=${schema.version_id}&table_id=${tableId}&limit=${PAGE_SIZE}&offset=${offset}`,
        { cache: "no-store" },
      );
      if (!response.ok) {
        const failure = await readRelayFailure(response);
        setNotice(failure.message);
        return;
      }
      const page = parseRecordPage(await response.json());
      if (!page) {
        setNotice("The record preview could not be read.");
        return;
      }
      setPreview(page);
    } catch {
      setNotice("The workspace service could not be reached.");
    } finally {
      setPreviewBusy(false);
    }
  }

  async function correct(column: DatasetColumn, role: string) {
    setBusyColumn(column.id);
    setNotice(null);
    try {
      const response = await fetch(`/api/relay/datasets/${dataset.id}/columns/${column.id}`, {
        method: "PATCH",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ semantic_role: role || null }),
      });
      if (!response.ok) {
        const failure = await readRelayFailure(response);
        setNotice(failure.message);
        return;
      }
      const corrected = parseColumnCorrection(await response.json());
      if (!corrected) {
        setNotice("The column update was not recognised.");
        return;
      }
      setTables((current) =>
        current.map((table) => ({
          ...table,
          columns: table.columns.map((item) => (item.id === corrected.column.id ? corrected.column : item)),
        })),
      );
      setStatus(corrected.status);
      setErrorCount(corrected.error_count);
      setWarningCount(corrected.warning_count);
      setErrorDetail(corrected.status === "ready" ? null : `Validation found ${corrected.error_count} blocking errors.`);
      const issueResponse = await fetch(`/api/relay/datasets/${dataset.id}/issues?version_id=${schema.version_id}`, {
        cache: "no-store",
      });
      if (issueResponse.ok) {
        const parsed = parseIssueList(await issueResponse.json());
        if (parsed) setIssues(parsed.issues);
      }
    } catch {
      setNotice("The workspace service could not be reached.");
    } finally {
      setBusyColumn(null);
    }
  }

  async function uploadVersion(file: File | null) {
    if (!file || uploadBusy) return;
    const problem = validateDatasetFile(file);
    if (problem) {
      setNotice(problem);
      return;
    }
    setUploadBusy(true);
    setNotice(null);
    const body = new FormData();
    body.append("file", file, file.name);
    try {
      const response = await fetch(`/api/relay/datasets/${dataset.id}/versions`, { method: "POST", body });
      if (!response.ok) {
        const failure = await readRelayFailure(response);
        setNotice(failure.message);
        return;
      }
      router.push(`/data/${dataset.id}`);
      router.refresh();
    } catch {
      setNotice("The workspace service could not be reached.");
    } finally {
      setUploadBusy(false);
    }
  }

  async function remove() {
    if (!window.confirm(`Delete ${dataset.name} and its versions?`)) return;
    const response = await fetch(`/api/relay/datasets/${dataset.id}`, { method: "DELETE" });
    if (!response.ok && response.status !== 204) {
      const failure = await readRelayFailure(response);
      setNotice(failure.message);
      return;
    }
    router.push("/data");
    router.refresh();
  }

  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-6">
      <div className="flex flex-col gap-3">
        <Link href="/data" className="text-body-sm text-link no-underline hover:underline">
          Data Explorer
        </Link>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-h1 text-foreground" title={dataset.name}>
            {formatDatasetLabel(dataset.name)}
          </h1>
          <DatasetStatus status={status} />
        </div>
        <p className="text-body text-muted-foreground" suppressHydrationWarning>
          {version ? `${version.filename} · version ${version.version_number} · ${formatTimestamp(version.uploaded_at)}` : "Dataset"}
        </p>
      </div>
      {notice ? (
        <p role="alert" className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
          {notice}
        </p>
      ) : null}
      {errorDetail ? (
        <p role="alert" className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
          {errorDetail}
        </p>
      ) : null}
      <section aria-labelledby="dataset-metadata" className="rounded-xl border border-card-border bg-card px-5 py-4 shadow-sm">
        <h2 id="dataset-metadata" className="text-h4 text-card-foreground">
          Metadata
        </h2>
        <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-3 md:grid-cols-4">
          <Meta label="File" value={version?.filename ?? "—"} />
          <Meta label="Type" value={version?.file_type === "xlsx" ? "Excel" : "CSV"} />
          <Meta label="Size" value={version ? formatBytes(version.file_size) : "—"} />
          <Meta label="Checksum" value={version ? version.checksum.slice(0, 12) : "—"} />
          <Meta label="Sheets" value={String(version?.sheet_count ?? tables.length)} />
          <Meta label="Rows" value={(version?.row_count ?? 0).toLocaleString("en")} />
          <Meta label="Columns" value={String(version?.column_count ?? 0)} />
          <Meta label="Quality" value={`${errorCount} errors · ${warningCount} warnings`} />
          <Meta
            label="Currency"
            value={
              currency === null
                ? "…"
                : currency.status === "known"
                  ? `${currency.currency_code ?? "Recorded in source column"}${
                      currency.provenance_type === "manual_admin"
                        ? " · dataset metadata"
                        : currency.provenance_type === "source_column"
                          ? " · source column"
                          : ""
                    }`
                  : "Not recorded"
            }
          />
        </dl>
        {currency?.status === "known" && currency.source_reference ? (
          <p className="mt-3 text-caption text-muted-foreground">Currency provenance: {currency.source_reference}</p>
        ) : null}
      </section>
      <div className="flex flex-wrap items-end gap-3">
        {dataset.versions.length > 1 ? (
          <label className="flex flex-col gap-1 text-caption text-muted-foreground">
            Version
            <select
              className="h-10 rounded-lg border border-input bg-surface px-3 text-body text-foreground"
              value={schema.version_id}
              onChange={(event) => router.push(`/data/${dataset.id}?version=${event.target.value}`)}
            >
              {dataset.versions.map((item) => (
                <option key={item.id} value={item.id}>
                  v{item.version_number}
                  {item.is_current ? " · current" : ""} · {item.filename}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        <label className={secondaryActionClass}>
          {uploadBusy ? "Uploading…" : "Upload newer version"}
          <input
            className="sr-only"
            type="file"
            accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            disabled={uploadBusy}
            onChange={(event) => {
              const file = event.target.files?.item(0) ?? null;
              event.target.value = "";
              void uploadVersion(file);
            }}
          />
        </label>
        <button type="button" className="text-body-sm text-danger" onClick={() => void remove()}>
          Delete dataset
        </button>
      </div>
      {tables.length > 0 ? (
        <div role="tablist" aria-label="Sheets" className="flex flex-wrap gap-2">
          {tables.map((table) => (
            <button
              key={table.id}
              type="button"
              role="tab"
              aria-selected={table.id === selected?.id}
              className={cn(
                "rounded-lg border px-3 py-2 text-body-sm",
                table.id === selected?.id
                  ? "border-primary bg-accent text-foreground"
                  : "border-border bg-surface text-muted-foreground hover:bg-muted",
              )}
              onClick={() => {
                setSelectedId(table.id);
                void loadPreview(table.id, 0);
              }}
            >
              {table.name}
              {table.is_empty ? " · empty" : ` · ${table.row_count.toLocaleString("en")}`}
            </button>
          ))}
        </div>
      ) : (
        <p className="text-body text-muted-foreground">This version has no sheets.</p>
      )}
      {selected ? (
        <p className="text-body-sm text-muted-foreground">
          {selected.suggested_domain_label
            ? `Suggested domain: ${selected.suggested_domain_label} (${formatConfidence(selected.domain_confidence)})`
            : "No domain suggested. Column meanings stay unassigned until a header matches confidently."}
        </p>
      ) : null}
      {selected ? (
        <SchemaTable table={selected} roles={schema.roles} busyColumn={busyColumn} onCorrect={(column, role) => void correct(column, role)} />
      ) : null}
      <IssueList issues={visibleIssues} />
      <RecordTable
        preview={preview}
        busy={previewBusy}
        onPage={(offset) => {
          if (selected) void loadPreview(selected.id, offset);
        }}
      />
    </div>
  );
}

function countLabel(count: number, singular: string, plural: string): string {
  return `${count} ${count === 1 ? singular : plural}`;
}

function Meta({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-caption text-muted-foreground">{label}</dt>
      <dd className="truncate text-body text-foreground">{value}</dd>
    </div>
  );
}

export function SchemaTable({
  table,
  roles,
  busyColumn,
  onCorrect,
}: {
  table: DatasetTable;
  roles: RoleOption[];
  busyColumn?: string | null;
  onCorrect?: (column: DatasetColumn, role: string) => void;
}) {
  return (
    <section aria-labelledby="dataset-schema" className="rounded-xl border border-card-border bg-card shadow-sm">
      <div className="border-b border-border px-5 py-4">
        <h2 id="dataset-schema" className="text-h4 text-card-foreground">
          Schema · {table.name}
        </h2>
      </div>
      {table.columns.length === 0 ? (
        <p className="px-5 py-8 text-body text-muted-foreground">This sheet has no columns.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[880px] border-collapse text-left">
            <thead>
              <tr className="border-b border-border text-caption text-muted-foreground">
                {["Column", "Meaning", "Confidence", "Type", "Nulls", "Distinct", "Duplicates", "Range", "Samples"].map((heading) => (
                  <th key={heading} className="px-3 py-2 font-medium">
                    {heading}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.columns.map((column) => {
                const possible = column.semantic_role ? null : column.candidates[0];
                return (
                  <tr key={column.id} className="border-b border-border align-top text-body-sm text-foreground">
                    <td className="px-3 py-2">{column.source_name}</td>
                    <td className="px-3 py-2">
                      <label className="sr-only" htmlFor={`role-${column.id}`}>
                        Meaning for {column.source_name}
                      </label>
                      <select
                        id={`role-${column.id}`}
                        className="h-9 max-w-52 rounded-lg border border-input bg-surface px-2 text-body-sm text-foreground"
                        value={column.semantic_role ?? ""}
                        disabled={!onCorrect || busyColumn === column.id}
                        onChange={(event) => onCorrect?.(column, event.target.value)}
                      >
                        <option value="">Unassigned</option>
                        {roles.map((role) => (
                          <option key={role.name} value={role.name}>
                            {role.label}
                          </option>
                        ))}
                      </select>
                      {possible ? (
                        <p className="mt-1 text-caption text-muted-foreground">
                          Possible {possible.label ?? possible.role} ({formatConfidence(possible.confidence)})
                        </p>
                      ) : null}
                    </td>
                    <td className="px-3 py-2">{formatConfidence(column.semantic_confidence)}</td>
                    <td className="px-3 py-2 capitalize">{column.inferred_type}</td>
                    <td className="px-3 py-2">{column.null_count}</td>
                    <td className="px-3 py-2">{column.distinct_count}</td>
                    <td className="px-3 py-2">{column.duplicate_count}</td>
                    <td className="px-3 py-2">{formatRange(column.min_value, column.max_value)}</td>
                    <td className="max-w-56 truncate px-3 py-2 text-muted-foreground">{column.sample_values.join(", ") || "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function IssueList({ issues }: { issues: DatasetIssue[] }) {
  const errors = issues.filter((issue) => issue.severity === "error");
  const warnings = issues.filter((issue) => issue.severity !== "error");
  const shown = [...errors, ...warnings].slice(0, 40);
  return (
    <section aria-labelledby="dataset-issues" className="rounded-xl border border-card-border bg-card shadow-sm">
      <div className="border-b border-border px-5 py-4">
        <h2 id="dataset-issues" className="text-h4 text-card-foreground">
          Validation
        </h2>
        <p className="mt-1 text-caption text-muted-foreground">
          {countLabel(errors.length, "error", "errors")} · {countLabel(warnings.length, "warning", "warnings")}. Source
          values are unchanged.
        </p>
      </div>
      {shown.length === 0 ? (
        <p className="px-5 py-8 text-body text-muted-foreground">No validation issues for this sheet.</p>
      ) : (
        <ul className="divide-y divide-border">
          {shown.map((issue) => (
            <li key={issue.id} className="px-5 py-3">
              <p className="text-body-sm text-foreground">
                <span className={issue.severity === "error" ? "text-danger" : "text-warning"}>
                  {issue.severity === "error" ? "Error" : "Warning"}
                </span>
                {issue.source_row ? ` · row ${issue.source_row}` : ""}
                {issue.column_name ? ` · ${issue.column_name}` : ""}
              </p>
              <p className="mt-1 text-body-sm text-muted-foreground">{issue.message}</p>
            </li>
          ))}
        </ul>
      )}
      {issues.length > shown.length ? (
        <p className="border-t border-border px-5 py-3 text-caption text-muted-foreground">
          Showing {shown.length} of {issues.length} issues.
        </p>
      ) : null}
    </section>
  );
}

export function RecordTable({
  preview,
  busy,
  onPage,
}: {
  preview: RecordPage | null;
  busy?: boolean;
  onPage?: (offset: number) => void;
}) {
  const offset = preview?.offset ?? 0;
  const count = preview?.rows.length ?? 0;
  const total = preview?.total ?? 0;
  return (
    <section aria-labelledby="dataset-preview" className="rounded-xl border border-card-border bg-card shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-4">
        <h2 id="dataset-preview" className="text-h4 text-card-foreground">
          Records{preview ? ` · ${preview.table_name}` : ""}
        </h2>
        <div className="flex items-center gap-2">
          <p className="text-caption text-muted-foreground">
            {total === 0 ? "0 rows" : `${(offset + 1).toLocaleString("en")}–${(offset + count).toLocaleString("en")} of ${total.toLocaleString("en")}`}
          </p>
          <button
            type="button"
            className={`${secondaryActionClass} disabled:cursor-not-allowed disabled:opacity-50`}
            disabled={!onPage || busy || offset === 0}
            onClick={() => onPage?.(Math.max(0, offset - PAGE_SIZE))}
          >
            Previous
          </button>
          <button
            type="button"
            className={`${primaryActionClass} disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground`}
            disabled={!onPage || busy || offset + count >= total}
            onClick={() => onPage?.(offset + PAGE_SIZE)}
          >
            Next
          </button>
        </div>
      </div>
      {!preview || preview.columns.length === 0 ? (
        <p className="px-5 py-8 text-body text-muted-foreground">{busy ? "Loading records…" : "No records to preview."}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] border-collapse text-left">
            <thead>
              <tr className="border-b border-border text-caption text-muted-foreground">
                <th className="px-3 py-2 font-medium">Row</th>
                {preview.columns.map((column, index) => (
                  <th key={`${column}-${index}`} className="px-3 py-2 font-medium">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {preview.rows.map((row) => (
                <tr key={row.row_index} className="border-b border-border text-body-sm text-foreground">
                  <td className="px-3 py-2 text-muted-foreground">{row.source_row}</td>
                  {preview.columns.map((column, index) => (
                    <td key={`${row.row_index}-${column}-${index}`} className="max-w-64 truncate px-3 py-2">
                      {row.values[index] ?? ""}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
