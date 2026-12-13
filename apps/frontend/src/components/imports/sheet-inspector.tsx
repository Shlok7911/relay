"use client";

import Link from "next/link";
import { useState, useSyncExternalStore } from "react";
import { useImportJob } from "@/components/imports/job-context";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { rememberedImportSnapshot, subscribeRememberedImport } from "@/lib/imports/created-store";
import { countMapLabel, driftLabel, entityLabel, formatReviewRank } from "@/lib/imports/format";
import { mappingMode } from "@/lib/imports/mapping";
import type { SheetView } from "@/lib/imports/types";
import { formatCount } from "@/lib/overview/format";
import { cn } from "@/lib/cn";

export function SheetInspector({ jobId, sheets }: { jobId: string; sheets: SheetView[] }) {
  const [selected, setSelected] = useState(sheets[0]?.name ?? "");
  const remembered = useSyncExternalStore(
    subscribeRememberedImport,
    () => rememberedImportSnapshot(jobId),
    () => null,
  );
  const sheet = sheets.find((item) => item.name === selected) ?? sheets[0];

  if (!sheet) {
    return (
      <div className="flex flex-col gap-6">
        <MappingHandoff />
        <p className="text-body text-muted-foreground">This import has no sheets to inspect.</p>
      </div>
    );
  }

  const explanation = remembered?.explanations[sheet.name] ?? [];

  return (
    <div className="flex flex-col gap-6">
      <MappingHandoff />
      {remembered && remembered.fingerprintMatches === false ? (
        <p className="rounded-xl border border-warning-border bg-warning-subtle px-4 py-3 text-body text-foreground">
          This file does not match the saved profile&apos;s structure.
        </p>
      ) : null}
      {remembered && remembered.savedMappingCount > 0 ? (
        <p className="text-body-sm text-muted-foreground">
          The upload included {remembered.savedMappingCount} saved profile{" "}
          {remembered.savedMappingCount === 1 ? "mapping" : "mappings"}. They are not applied until mapping is confirmed.
        </p>
      ) : null}
      {remembered && remembered.drift.length > 0 ? (
        <section aria-labelledby="import-drift" className="rounded-xl border border-warning-border bg-warning-subtle px-4 py-4">
          <h2 id="import-drift" className="text-h4 text-foreground">
            Profile differences
          </h2>
          <ul className="mt-3 flex flex-col gap-2">
            {remembered.drift.map((item, index) => (
              <li key={`${item.kind}-${item.sheet_name ?? ""}-${index}`} className="text-body-sm text-foreground">
                <span className="font-medium">{driftLabel(item.kind)}</span>
                {item.sheet_name ? ` · ${item.sheet_name}` : ""}
                {item.source_field ? ` · ${item.source_field}` : ""}
                {item.previous_value || item.current_value
                  ? ` · ${item.previous_value ?? "—"} → ${item.current_value ?? "—"}`
                  : ""}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <div className="flex flex-col gap-3">
        <h2 className="text-h4 text-foreground">Sheets</h2>
        <div role="tablist" aria-label="Discovered sheets" className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
          {sheets.map((item) => {
            const active = item.name === sheet.name;
            return (
              <button
                key={item.name}
                type="button"
                role="tab"
                id={`sheet-tab-${item.name}`}
                aria-selected={active}
                aria-controls="sheet-panel"
                className={cn(
                  "rounded-lg border px-3 py-2 text-left text-body-sm",
                  active
                    ? "border-primary bg-accent text-accent-foreground"
                    : "border-border bg-card text-foreground hover:bg-muted",
                )}
                onClick={() => setSelected(item.name)}
              >
                <span className="block">{item.name}</span>
                <span className="block text-caption text-muted-foreground">{entityLabel(item.classified_entity)}</span>
              </button>
            );
          })}
        </div>
      </div>

      <section
        role="tabpanel"
        id="sheet-panel"
        aria-labelledby={`sheet-tab-${sheet.name}`}
        className="flex flex-col gap-4 rounded-xl border border-card-border bg-card p-5 shadow-sm"
      >
        <div className="flex flex-col gap-2">
          <h2 className="text-h3 text-card-foreground">{sheet.name}</h2>
          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            <div>
              <dt className="text-caption text-muted-foreground">Canonical entity</dt>
              <dd className="mt-1 text-body text-foreground">
                {entityLabel(sheet.classified_entity)}
                {sheet.classified_entity ? (
                  <span className="mt-1 block text-caption text-muted-foreground">{sheet.classified_entity}</span>
                ) : (
                  <span className="mt-1 block text-caption text-muted-foreground">No entity was assigned.</span>
                )}
              </dd>
            </div>
            <div>
              <dt className="text-caption text-muted-foreground">Review rank</dt>
              <dd className="mt-1 text-body text-foreground">{formatReviewRank(sheet.classification_rank)}</dd>
            </div>
            <div>
              <dt className="text-caption text-muted-foreground">Rows</dt>
              <dd className="mt-1 text-body text-foreground">{formatCount(sheet.row_count)}</dd>
            </div>
            <div>
              <dt className="text-caption text-muted-foreground">Columns</dt>
              <dd className="mt-1 text-body text-foreground">{formatCount(sheet.column_count)}</dd>
            </div>
            <div>
              <dt className="text-caption text-muted-foreground">Header row</dt>
              <dd className="mt-1 text-body text-foreground">
                {sheet.header_row + 1}
                <span className="mt-1 block text-caption text-muted-foreground">Stored index {sheet.header_row}</span>
              </dd>
            </div>
          </dl>
          {explanation.length > 0 ? (
            <div>
              <h3 className="text-label text-muted-foreground uppercase">Classification notes</h3>
              <ul className="mt-2 flex flex-col gap-1">
                {explanation.map((line, index) => (
                  <li key={`${index}-${line}`} className="text-body-sm text-foreground">
                    {line}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>

        <div className="hidden md:block">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[48rem] border-collapse text-left">
              <caption className="sr-only">Columns in {sheet.name}</caption>
              <thead className="bg-table-header text-caption text-muted-foreground">
                <tr>
                  <th scope="col" className="px-3 py-2 font-medium">Source</th>
                  <th scope="col" className="px-3 py-2 font-medium">Ordinal</th>
                  <th scope="col" className="px-3 py-2 font-medium">Inferred type</th>
                  <th scope="col" className="px-3 py-2 font-medium">Nulls</th>
                  <th scope="col" className="px-3 py-2 font-medium">Distinct</th>
                  <th scope="col" className="px-3 py-2 font-medium">Samples</th>
                  <th scope="col" className="px-3 py-2 font-medium">Date formats</th>
                  <th scope="col" className="px-3 py-2 font-medium">Currencies</th>
                  <th scope="col" className="px-3 py-2 font-medium">Patterns</th>
                </tr>
              </thead>
              <tbody>
                {sheet.columns.map((column) => (
                  <tr key={`${column.ordinal}-${column.source_name}`} className="border-t border-table-border align-top">
                    <th scope="row" className="px-3 py-3 text-body text-foreground">{column.source_name}</th>
                    <td className="px-3 py-3 text-body-sm text-foreground">{column.ordinal}</td>
                    <td className="px-3 py-3 text-body-sm text-foreground">{column.inferred_type ?? "Unknown"}</td>
                    <td className="px-3 py-3 text-body-sm text-foreground">{formatCount(column.null_count)}</td>
                    <td className="px-3 py-3 text-body-sm text-foreground">{formatCount(column.distinct_count)}</td>
                    <td className="px-3 py-3 text-body-sm text-foreground">{column.sample_values.join(", ") || "None"}</td>
                    <td className="px-3 py-3 text-body-sm text-foreground">{countMapLabel(column.date_formats)}</td>
                    <td className="px-3 py-3 text-body-sm text-foreground">{countMapLabel(column.currencies)}</td>
                    <td className="px-3 py-3 text-body-sm text-foreground">{column.pattern_tags.join(", ") || "None"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <ul className="flex flex-col gap-3 md:hidden">
          {sheet.columns.map((column) => (
            <li key={`${column.ordinal}-${column.source_name}`} className="rounded-lg border border-border bg-surface px-4 py-3">
              <h3 className="text-body text-foreground">{column.source_name}</h3>
              <dl className="mt-2 grid grid-cols-2 gap-2">
                <Field label="Ordinal" value={String(column.ordinal)} />
                <Field label="Inferred type" value={column.inferred_type ?? "Unknown"} />
                <Field label="Nulls" value={formatCount(column.null_count)} />
                <Field label="Distinct" value={formatCount(column.distinct_count)} />
                <Field label="Samples" value={column.sample_values.join(", ") || "None"} />
                <Field label="Date formats" value={countMapLabel(column.date_formats)} />
                <Field label="Currencies" value={countMapLabel(column.currencies)} />
                <Field label="Patterns" value={column.pattern_tags.join(", ") || "None"} />
              </dl>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

function MappingHandoff() {
  const job = useImportJob();
  const mode = mappingMode(job.status);
  const href = `/imports/${job.id}/mapping`;
  const copy =
    mode === "edit" && job.status === "needs_review"
      ? "This import needs review. Continue to mapping to accept, change, or reject each suggestion. Nothing is saved until you confirm."
      : mode === "edit" && job.status === "failed"
        ? "This import is marked failed. You can still continue to mapping and confirm decisions for each column."
        : mode === "edit"
          ? "Suggestions are ready to review. They are not applied until you confirm a decision for every column."
          : mode === "confirmed"
            ? "Mappings are confirmed. This screen does not reopen them for editing."
            : mode === "locked"
              ? "Mapping is confirmed and this import can no longer be changed."
              : "Mapping is not available for this import.";
  const label =
    mode === "edit" ? "Continue to mapping" : mode === "confirmed" || mode === "locked" ? "View mapping" : "View mapping status";

  return (
    <section aria-labelledby="inspect-mapping" className="flex flex-col gap-3 rounded-xl border border-card-border bg-card p-4 shadow-sm sm:flex-row sm:items-center sm:justify-between sm:p-5">
      <div className="min-w-0">
        <h2 id="inspect-mapping" className="text-h4 text-card-foreground">
          Mapping
        </h2>
        <p className="mt-1 max-w-2xl text-body-sm text-muted-foreground">{copy}</p>
      </div>
      <Link href={href} className={`${primaryActionClass} w-full sm:w-auto`}>
        {label}
      </Link>
    </section>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-caption text-muted-foreground">{label}</dt>
      <dd className="mt-1 break-words text-body-sm text-foreground">{value}</dd>
    </div>
  );
}
