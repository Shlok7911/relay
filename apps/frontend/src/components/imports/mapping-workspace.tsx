"use client";

import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { useRouter } from "next/navigation";
import { MappingAssist } from "@/components/imports/mapping-assist";
import { MappingColumn } from "@/components/imports/mapping-column";
import { MappingSettled } from "@/components/imports/mapping-settled";
import { MappingSummary } from "@/components/imports/mapping-summary";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { detailFromBody } from "@/lib/api/errors";
import { cn } from "@/lib/cn";
import { entityLabel, formatReviewRank } from "@/lib/imports/format";
import { withAssistFields, type AssistSnapshot, type ProposalReviewMap } from "@/lib/imports/assist";
import {
  canonicalOptions,
  columnDomId,
  columnSuggestions,
  confirmationPayload,
  decisionFromSuggestion,
  duplicateSources,
  getDecision,
  hasAnySuggestion,
  hasDraftDecisions,
  initialMappingSheet,
  mappingMode,
  pendingSuggestionCount,
  reviewMappings,
  sheetDecisionCount,
  suggestionApplies,
  suggestionsForSheet,
  withDecision,
  withSuggestedDecisions,
  type DecisionMap,
  type DraftDecision,
} from "@/lib/imports/mapping";
import { parseMappingConfirmed } from "@/lib/imports/parse";
import type { ImportJob, MappingConfirmed, MappingProfile, SheetView, Suggestion, SuggestionList } from "@/lib/imports/types";
import { formatCount } from "@/lib/overview/format";

export function MappingWorkspace({
  job,
  sheets,
  suggestions,
  initialAssist,
  initialSheet = null,
  profiles = [],
}: {
  job: ImportJob;
  sheets: SheetView[];
  suggestions: SuggestionList | null;
  initialAssist: AssistSnapshot;
  initialSheet?: string | null;
  profiles?: MappingProfile[];
}) {
  const router = useRouter();
  const [selected, setSelected] = useState(() =>
    initialMappingSheet(
      sheets.map((sheet) => sheet.name),
      initialSheet,
    ),
  );
  const [decisions, setDecisions] = useState<DecisionMap>({});
  const [assist, setAssist] = useState<AssistSnapshot>(initialAssist);
  const [reviews, setReviews] = useState<ProposalReviewMap>({});
  const [confirmed, setConfirmed] = useState<MappingConfirmed | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [profileId, setProfileId] = useState(profiles[0]?.id ?? "");
  const [applyingProfile, setApplyingProfile] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const submittingRef = useRef(false);
  const mode = mappingMode(job.status);
  const showEditor = mode === "edit" && confirmed === null;
  const dirty = showEditor && hasDraftDecisions(decisions);

  useEffect(() => {
    if (!dirty) return;
    const onLeave = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", onLeave);
    return () => window.removeEventListener("beforeunload", onLeave);
  }, [dirty]);

  if (mode === "locked") {
    return <MappingSettled job={job} confirmed={null} mode="locked" />;
  }
  if (mode === "unavailable") {
    return <MappingSettled job={job} confirmed={null} mode="unavailable" />;
  }
  if (confirmed || mode === "confirmed") {
    return <MappingSettled job={job} confirmed={confirmed} mode="confirmed" />;
  }
  if (!suggestions) {
    return <p className="text-body text-muted-foreground">Suggestions could not be loaded.</p>;
  }

  const active = sheets.find((sheet) => sheet.name === selected) ?? sheets[0];
  const review = reviewMappings(sheets, decisions);
  const columnTotal = sheets.reduce((count, sheet) => count + sheet.columns.length, 0);

  function updateDecision(sheetName: string, sourceField: string, decision: DraftDecision) {
    setError(null);
    setDecisions((current) => withDecision(current, sheetName, sourceField, decision));
  }

  function storeAssist(next: AssistSnapshot) {
    const previousId = assist.phase === "run" ? assist.run.run_id : null;
    const nextId = next.phase === "run" ? next.run.run_id : null;
    if (previousId !== nextId) setReviews({});
    setAssist(next);
  }

  function acceptProposal(sheetName: string, sourceField: string, decision: DraftDecision, key: string) {
    updateDecision(sheetName, sourceField, decision);
    setReviews((current) => ({ ...current, [key]: "accepted" }));
  }

  function rejectProposal(key: string) {
    setReviews((current) => ({ ...current, [key]: "rejected" }));
  }

  function acceptSuggestion(sheetName: string, suggestion: Suggestion) {
    const entity = sheets.find((sheet) => sheet.name === sheetName)?.classified_entity ?? null;
    if (!suggestionApplies(suggestion, entity)) return;
    const decision = decisionFromSuggestion(suggestion);
    if (!decision) return;
    updateDecision(sheetName, suggestion.source_field, decision);
  }

  async function applyProfile() {
    if (!profileId || applyingProfile || submittingRef.current) return;
    setApplyingProfile(true);
    setError(null);
    try {
      const response = await fetch(`/api/relay/imports/${job.id}/mapping-profile`, {
        method: "POST",
        headers: { Accept: "application/json", "Content-Type": "application/json" },
        body: JSON.stringify({ profile_id: profileId }),
        cache: "no-store",
      });
      let body: unknown = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      if (!response.ok) {
        setApplyingProfile(false);
        setError(detailFromBody(body)?.message ?? "The saved profile could not be applied.");
        return;
      }
      const parsed = parseMappingConfirmed(body);
      if (!parsed) {
        setApplyingProfile(false);
        setError("The confirmation response was not recognised.");
        return;
      }
      setConfirmed(parsed);
      router.refresh();
    } catch {
      setApplyingProfile(false);
      setError("The workspace service could not be reached.");
    }
  }

  async function confirm() {
    if (submittingRef.current) return;
    const payload = confirmationPayload(sheets, decisions);
    if (!payload) return;
    submittingRef.current = true;
    setSubmitting(true);
    setError(null);
    try {
      const response = await fetch(`/api/relay/imports/${job.id}/mappings`, {
        method: "PUT",
        headers: { Accept: "application/json", "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        cache: "no-store",
      });
      let body: unknown = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      if (!response.ok) {
        submittingRef.current = false;
        setSubmitting(false);
        setError(detailFromBody(body)?.message ?? "Mappings could not be confirmed.");
        return;
      }
      const parsed = parseMappingConfirmed(body);
      if (!parsed) {
        submittingRef.current = false;
        setSubmitting(false);
        setError("The confirmation response was not recognised.");
        return;
      }
      setConfirmed(parsed);
      router.refresh();
    } catch {
      submittingRef.current = false;
      setSubmitting(false);
      setError("The workspace service could not be reached.");
    }
  }

  function jump(sheetName: string, columnIndex: number) {
    setSelected(sheetName);
    const sheetIndex = sheets.findIndex((sheet) => sheet.name === sheetName);
    const id = columnDomId(sheetIndex, columnIndex);
    requestAnimationFrame(() => {
      const node = document.getElementById(id);
      node?.scrollIntoView({ block: "center" });
      if (node instanceof HTMLElement) node.focus();
    });
  }

  function onTabKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (!active || sheets.length === 0) return;
    const current = Math.max(0, sheets.findIndex((sheet) => sheet.name === active.name));
    let next = current;
    if (event.key === "ArrowRight" || event.key === "ArrowDown") next = (current + 1) % sheets.length;
    else if (event.key === "ArrowLeft" || event.key === "ArrowUp") next = (current - 1 + sheets.length) % sheets.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = sheets.length - 1;
    else return;
    event.preventDefault();
    setSelected(sheets[next].name);
    document.getElementById(`mapping-tab-${next}`)?.focus();
  }

  if (!active || columnTotal === 0) {
    return <p className="text-body text-muted-foreground">This import has no source columns to map.</p>;
  }

  const sheetSuggestions = suggestionsForSheet(suggestions, active.name);
  const assistSuggestions = assist.phase === "run" ? assist.run.suggestions : [];
  const suggestedOptions = canonicalOptions(suggestions, active.classified_entity);
  const options = withAssistFields(suggestedOptions, active.classified_entity, assistSuggestions, reviews);
  const fieldHelp = active.classified_entity
    ? options.length === 0
      ? `No canonical field was suggested for ${entityLabel(active.classified_entity)}. Keep columns as custom attributes or ignore them.`
      : options.length > suggestedOptions.length
        ? `Canonical fields include suggestions for ${entityLabel(active.classified_entity)} and AI proposals you have accepted. Each field can be used once on this sheet.`
        : `Canonical fields you can map to are the ones suggestions named for ${entityLabel(active.classified_entity)}. Each field can be used once on this sheet.`
    : "This sheet has no classified entity. Columns can be kept as custom attributes or ignored. AI assistance is unavailable for this sheet because no canonical entity was assigned.";
  const activeIndex = Math.max(0, sheets.findIndex((sheet) => sheet.name === active.name));

  return (
    <div className="flex flex-col gap-6 lg:grid lg:grid-cols-[minmax(0,1fr)_20rem] lg:items-start">
      <div className="flex min-w-0 flex-col gap-6">
        <div className="flex flex-col gap-2">
          <h2 className="text-h3 text-foreground">Mapping</h2>
          <p className="max-w-3xl text-body text-muted-foreground">
            Accept all applies the canonical suggestions. When two columns claim one field, the column with that name keeps it and the other stays Custom. Nothing is saved until you confirm.
            Refreshing or leaving this page may discard anything you have not confirmed.
          </p>
        </div>
        {job.status === "needs_review" ? (
          <p className="rounded-xl border border-warning-border bg-warning-subtle px-4 py-3 text-body text-foreground">
            This import needs review. Suggestions stay unconfirmed until you submit them.
          </p>
        ) : null}
        {job.status === "failed" ? (
          <p className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
            This import is marked failed. You can still review suggestions and confirm mapping decisions.
          </p>
        ) : null}
        {profiles.length > 0 ? (
          <div className="flex max-w-xl flex-col gap-2 rounded-xl border border-card-border bg-card p-4 shadow-sm">
            <h3 className="text-h4 text-card-foreground">Saved profile</h3>
            <p className="text-body-sm text-muted-foreground">
              Choosing a profile saved from the same workbook completes this step and keeps those decisions.
            </p>
            <select
              className="h-10 rounded-lg border border-input bg-surface px-3 text-body text-foreground"
              value={profileId}
              disabled={applyingProfile || submitting}
              onChange={(event) => setProfileId(event.target.value)}
            >
              {profiles.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} · version {item.version}
                </option>
              ))}
            </select>
            <button
              type="button"
              className={`${primaryActionClass} w-fit disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground`}
              disabled={!profileId || applyingProfile || submitting}
              onClick={() => void applyProfile()}
            >
              {applyingProfile ? "Applying profile…" : "Use this profile"}
            </button>
          </div>
        ) : null}
        {!hasAnySuggestion(suggestions) ? (
          <p className="rounded-xl border border-border bg-surface-secondary px-4 py-3 text-body text-foreground">
            The server did not return any mapping suggestions. Choose a decision for each column.
          </p>
        ) : null}

        <MappingAssist
          jobId={job.id}
          sheets={sheets}
          activeSheet={active.name}
          assist={assist}
          reviews={reviews}
          decisions={decisions}
          busy={submitting}
          onSnapshot={storeAssist}
          onAccept={acceptProposal}
          onReject={rejectProposal}
          onJump={jump}
        />

        <div className="flex flex-col gap-3">
          <h3 className="text-h4 text-foreground">Sheets</h3>
          <div role="tablist" aria-label="Imported sheets" className="flex flex-col gap-2 sm:flex-row sm:flex-wrap" onKeyDown={onTabKeyDown}>
            {sheets.map((sheet, index) => {
              const progress = sheetDecisionCount(sheet, decisions);
              const current = sheet.name === active.name;
              const reviewed = progress.total > 0 && progress.done === progress.total;
              return (
                <button
                  key={sheet.name}
                  type="button"
                  role="tab"
                  id={`mapping-tab-${index}`}
                  aria-selected={current}
                  aria-controls="mapping-panel"
                  tabIndex={current ? 0 : -1}
                  className={cn(
                    "rounded-lg border px-3 py-2 text-left text-body-sm",
                    current
                      ? "border-primary bg-accent text-accent-foreground"
                      : reviewed
                        ? "border-success-border bg-success-subtle text-foreground"
                        : "border-border bg-card text-foreground hover:bg-muted",
                  )}
                  onClick={() => setSelected(sheet.name)}
                >
                  <span className="block">{sheet.name}</span>
                  <span className="block text-caption text-muted-foreground">
                    {entityLabel(sheet.classified_entity)} · {formatCount(sheet.row_count)} rows
                  </span>
                  <span className="block text-caption text-muted-foreground">
                    {reviewed
                      ? `${formatCount(progress.total)} columns reviewed`
                      : `${formatCount(progress.done)} of ${formatCount(progress.total)} decided`}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        <section
          role="tabpanel"
          id="mapping-panel"
          aria-labelledby={`mapping-tab-${activeIndex}`}
          className="flex flex-col gap-4"
        >
          <div>
            <h3 className="text-h3 text-foreground">{active.name}</h3>
            <p className="mt-1 text-body-sm text-muted-foreground">
              {entityLabel(active.classified_entity)}
              {active.classified_entity ? ` · ${active.classified_entity}` : ""} · {formatCount(active.column_count)}{" "}
              {active.column_count === 1 ? "column" : "columns"} · header row {active.header_row + 1}
            </p>
            <p className="mt-2 max-w-3xl text-body-sm text-muted-foreground">
              {fieldHelp} Sheet classification review rank {formatReviewRank(active.classification_rank)}.
            </p>
          </div>
          <div className="flex flex-col gap-4">
            {active.columns.map((column, columnIndex) => {
              const decision = getDecision(decisions, active.name, column.source_name);
              const field = decision?.disposition === "map" ? decision.canonicalField : "";
              return (
                <MappingColumn
                  key={`${column.ordinal}-${column.source_name}`}
                  id={columnDomId(activeIndex, columnIndex)}
                  column={column}
                  entity={active.classified_entity}
                  suggestions={columnSuggestions(sheetSuggestions, column.source_name)}
                  options={options}
                  decision={decision}
                  duplicateSources={field ? duplicateSources(review, active.name, column.source_name, field) : []}
                  disabled={submitting}
                  onDisposition={(disposition) =>
                    updateDecision(
                      active.name,
                      column.source_name,
                      disposition === "map" ? { disposition: "map", canonicalField: "" } : { disposition },
                    )
                  }
                  onField={(next) =>
                    updateDecision(active.name, column.source_name, { disposition: "map", canonicalField: next })
                  }
                  onAccept={(suggestion) => acceptSuggestion(active.name, suggestion)}
                />
              );
            })}
          </div>
        </section>
      </div>
      <MappingSummary
        review={review}
        pendingSuggestions={pendingSuggestionCount(sheets, suggestions, decisions)}
        submitting={submitting}
        error={error}
        onAcceptSuggestions={() => {
          setError(null);
          setDecisions((current) => withSuggestedDecisions(sheets, suggestions, current));
        }}
        onConfirm={() => void confirm()}
        onJump={(issue) => jump(issue.sheetName, issue.columnIndex)}
      />
    </div>
  );
}
