import { secondaryActionClass } from "@/components/imports/imports-layout";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { cn } from "@/lib/cn";
import type { MappingMode } from "@/lib/imports/mapping";
import {
  relationshipCounts,
  relationshipResolveBlock,
  type RelationshipDefinitionList,
  type RelationshipSummary,
} from "@/lib/imports/relationships";
import { formatCount } from "@/lib/overview/format";

export function RelationshipToolbar({
  mode,
  definitions,
  busy,
  error,
  summary,
  showRejected,
  onShowRejected,
  onDetect,
  onValidate,
  onResolve,
}: {
  mode: MappingMode;
  definitions: RelationshipDefinitionList;
  busy: boolean;
  error: string | null;
  summary: RelationshipSummary | null;
  showRejected: boolean;
  onShowRejected: (value: boolean) => void;
  onDetect: () => void;
  onValidate: () => void;
  onResolve: () => void;
}) {
  const counts = relationshipCounts(definitions);
  const writable = mode === "confirmed";
  const detected = definitions.detected;
  const block = relationshipResolveBlock(definitions);
  const rejected = definitions.detected
    ? definitions.definitions.filter((definition) => definition.status === "rejected").length
    : 0;
  const resolveDisabled = !detected || block !== null || busy;

  return (
    <div className="flex flex-col gap-4" aria-busy={busy}>
      <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          <Count label="Trusted" value={counts.trusted} />
          <Count label="Suggested" value={counts.suggested} />
          <Count label="Approved" value={counts.approved} />
          <Count label="Invalid" value={counts.invalid} />
          <Count label="Mapping revision" value={counts.mappingRevision} />
        </dl>
        {writable ? (
          <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
            <button
              type="button"
              className={cn(primaryActionClass, "disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground")}
              disabled={busy}
              onClick={onDetect}
            >
              {detected ? "Update suggestions" : "Generate relationships"}
            </button>
            {detected ? (
              <button
                type="button"
                className={cn(secondaryActionClass, "disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground")}
                disabled={busy}
                onClick={onValidate}
              >
                Validate
              </button>
            ) : null}
            {detected ? (
              <button
                type="button"
                className={cn(secondaryActionClass, "disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground")}
                disabled={resolveDisabled}
                aria-describedby={block ? "relationship-resolve-reason" : undefined}
                onClick={onResolve}
              >
                Resolve
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
      {writable && detected && block === "suggested" ? (
        <p id="relationship-resolve-reason" className="text-body-sm text-muted-foreground">
          Resolve is unavailable while a relationship needs review.
        </p>
      ) : null}
      {writable && detected && block === "invalid" ? (
        <p id="relationship-resolve-reason" className="text-body-sm text-muted-foreground">
          Resolve is unavailable while a relationship is invalid.
        </p>
      ) : null}
      {mode === "edit" || mode === "unavailable" ? (
        <p className="text-body text-foreground">Confirm the mapping before generating relationships.</p>
      ) : null}
      {(mode === "confirmed" || mode === "locked") && !detected ? (
        <p className="text-body text-foreground">Relationships have not been generated for this mapping revision.</p>
      ) : null}
      {(mode === "confirmed" || mode === "locked") && detected && definitions.definitions.length === 0 ? (
        <p className="text-body text-foreground">No relationships were found for the mapped entities.</p>
      ) : null}
      {writable && rejected > 0 ? (
        <label className="inline-flex items-center gap-2 text-body-sm text-foreground">
          <input type="checkbox" checked={showRejected} onChange={(event) => onShowRejected(event.target.checked)} />
          Show rejected
        </label>
      ) : null}
      {rejected > 0 && !showRejected ? (
        <p className="text-caption text-muted-foreground">Rejected relationships are hidden.</p>
      ) : null}
      {error ? (
        <p role="alert" className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
          {error}
        </p>
      ) : null}
      {summary ? <ResolutionSummary summary={summary} /> : null}
    </div>
  );
}

function Count({ label, value }: { label: string; value: number }) {
  return (
    <div>
      <dt className="text-caption text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-body text-foreground">{formatCount(value)}</dd>
    </div>
  );
}

function ResolutionSummary({ summary }: { summary: RelationshipSummary }) {
  const rows: Array<[string, string]> = [
    ["Job", summary.job_id],
    ["Mapping profile", summary.mapping_profile_id],
    ["Scope", summary.scope],
    ["Schema version", summary.schema_version],
    ["Mapping revision", formatCount(summary.mapping_revision)],
    ["Resolved", formatCount(summary.resolved_count)],
    ["Missing", formatCount(summary.missing_count)],
    ["Ambiguous", formatCount(summary.ambiguous_count)],
    ["Empty", formatCount(summary.empty_count)],
    ["Target absent", formatCount(summary.target_absent_count)],
    ["Blocking issues", formatCount(summary.blocking_issue_count)],
    ["Warnings", formatCount(summary.warning_count)],
    ["Ready for import", summary.ready_for_import ? "Yes" : "No"],
    ["Dependency order", listed(summary.dependency_order)],
    ["Self references", listed(summary.self_references)],
    ["Entity cycles", summary.entity_cycles.length === 0 ? "None" : summary.entity_cycles.map((cycle) => cycle.join(" → ")).join("; ")],
    ["Blocked entities", listed(summary.blocked_entities)],
  ];
  return (
    <section aria-label="Resolution summary" className="rounded-xl border border-card-border bg-card p-4 shadow-sm">
      <h2 className="text-h4 text-card-foreground">Resolution summary</h2>
      <dl className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {rows.map(([label, value]) => (
          <div key={label} className="min-w-0">
            <dt className="text-caption text-muted-foreground">{label}</dt>
            <dd className="mt-1 break-all text-body-sm text-foreground">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function listed(values: readonly string[]): string {
  return values.length === 0 ? "None" : values.join(", ");
}
