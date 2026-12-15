"use client";

import { useId, useState } from "react";
import { ArrowRight, ChevronDown } from "lucide-react";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import { cn } from "@/lib/cn";
import {
  canApproveRelationship,
  cardinalityPlainLabel,
  evidenceWarnings,
  queryUseLabel,
  relationshipConnectionSummary,
  relationshipDatasetName,
  relationshipFieldName,
  relationshipLimitation,
  relationshipPlainExplanation,
  relationshipStatusLabel,
  relationshipStatusTone,
  type GovernedRelationship,
  type RelationshipStatusTone,
} from "@/lib/data/relationships";

const TONE_CLASS: Record<RelationshipStatusTone, string> = {
  success: "border-success-border bg-success-background text-success",
  warning: "border-warning-border bg-warning-background text-warning",
  danger: "border-danger-border bg-danger-background text-danger",
  muted: "border-border bg-muted text-muted-foreground",
  info: "border-info-border bg-info-background text-info",
};

export function RelationshipCard({
  row,
  busy,
  onAction,
}: {
  row: GovernedRelationship;
  busy: boolean;
  onAction: (path: string) => void;
}) {
  const [detailsOpen, setDetailsOpen] = useState(false);
  const detailsId = useId();
  const tone = relationshipStatusTone(row);
  const limitation = relationshipLimitation(row);
  const warnings = evidenceWarnings(row);
  const sourceDataset = relationshipDatasetName(row, "source");
  const targetDataset = relationshipDatasetName(row, "target");
  const sourceField = relationshipFieldName(row, "source");
  const targetField = relationshipFieldName(row, "target");

  return (
    <article className="rounded-xl border border-card-border bg-card p-5 shadow-sm">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2 text-body text-foreground">
            <span className="font-medium">{sourceDataset}</span>
            <ArrowRight className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            <span className="font-medium">{targetDataset}</span>
          </div>
          <p className="mt-2 text-body-sm text-muted-foreground">{relationshipConnectionSummary(row)}</p>
        </div>
        <span className={cn("inline-flex items-center rounded-md border px-2 py-0.5 text-caption", TONE_CLASS[tone])}>
          {relationshipStatusLabel(row)}
        </span>
      </div>

      <dl className="mt-4 grid gap-3 sm:grid-cols-2">
        <div>
          <dt className="text-label text-muted-foreground uppercase">Connecting fields</dt>
          <dd className="mt-1 text-body text-foreground">
            {sourceField}
            {sourceField.toLowerCase() === targetField.toLowerCase() ? null : ` → ${targetField}`}
          </dd>
        </div>
        <div>
          <dt className="text-label text-muted-foreground uppercase">How they relate</dt>
          <dd className="mt-1 text-body text-foreground">{cardinalityPlainLabel(row.cardinality)}</dd>
        </div>
      </dl>

      <p className="mt-4 text-body text-foreground">{relationshipPlainExplanation(row)}</p>

      {limitation ? (
        <p className="mt-3 rounded-lg border border-border bg-surface-sunken px-3 py-2 text-body-sm text-muted-foreground">
          {limitation}
        </p>
      ) : (
        <p className="mt-3 text-body-sm text-success">{queryUseLabel(row)}</p>
      )}

      {warnings.length > 0 ? (
        <ul className="mt-3 list-disc pl-5 text-body-sm text-muted-foreground">
          {warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      ) : null}

      <div className="mt-4 border-t border-border pt-3">
        <button
          type="button"
          className="inline-flex cursor-pointer items-center gap-2 text-body-sm text-link"
          aria-expanded={detailsOpen}
          aria-controls={detailsId}
          onClick={() => setDetailsOpen((open) => !open)}
        >
          Technical details
          <ChevronDown
            className={cn("size-4 transition-transform duration-fast", detailsOpen && "rotate-180")}
            aria-hidden="true"
          />
        </button>
        {detailsOpen ? (
          <div id={detailsId} className="mt-3 flex flex-col gap-4">
            <dl className="grid grid-cols-2 gap-2 text-body-sm">
              <dt className="text-muted-foreground">Cardinality</dt>
              <dd>{row.cardinality.replaceAll("_", "-")}</dd>
              <dt className="text-muted-foreground">Confidence</dt>
              <dd>{row.confidence}</dd>
              <dt className="text-muted-foreground">Coverage</dt>
              <dd>{String(row.evidence.referential_coverage ?? "—")}</dd>
              <dt className="text-muted-foreground">Overlap</dt>
              <dd>{String(row.evidence.overlap_count ?? "—")}</dd>
              <dt className="text-muted-foreground">Null rate</dt>
              <dd>{String(row.evidence.source_null_percentage ?? "—")}</dd>
              <dt className="text-muted-foreground">Fan-out</dt>
              <dd>{row.fan_out_risk}</dd>
              <dt className="text-muted-foreground">Approval</dt>
              <dd>{row.approval_status}</dd>
              <dt className="text-muted-foreground">Validation</dt>
              <dd>{row.validation_status}</dd>
              <dt className="text-muted-foreground">Queries</dt>
              <dd>{row.safe_for_execution ? "Executable" : "Blocked"}</dd>
              <dt className="text-muted-foreground">Decision</dt>
              <dd>{row.decision_actor ? row.decision_actor : "—"}</dd>
            </dl>
            {row.decision_at ? (
              <p className="text-caption text-muted-foreground">Decision recorded {row.decision_at}.</p>
            ) : null}
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                className={primaryActionClass}
                disabled={busy || !canApproveRelationship(row)}
                onClick={() => onAction(`/api/relay/relationships/${row.id}/approve`)}
              >
                Approve
              </button>
              <button
                type="button"
                className={secondaryActionClass}
                disabled={busy}
                onClick={() => onAction(`/api/relay/relationships/${row.id}/reject`)}
              >
                Reject
              </button>
            </div>
            <p className="text-caption text-muted-foreground">
              Approval still requires backend validation. Stale or unsafe connections cannot become executable from this
              screen alone.
            </p>
          </div>
        ) : null}
      </div>
    </article>
  );
}
