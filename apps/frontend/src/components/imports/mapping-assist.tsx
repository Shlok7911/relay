"use client";

import { useRef, useState } from "react";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { cn } from "@/lib/cn";
import {
  assistSnapshotFrom,
  draftSummary,
  failureCodeText,
  originText,
  proposalKey,
  proposalsForSheet,
  representProposal,
  sameDraft,
  unassignedSheets,
  type AssistSnapshot,
  type ProposalReviewMap,
} from "@/lib/imports/assist";
import { dispositionLabel, entityLabel, formatReviewRank } from "@/lib/imports/format";
import { getDecision, type DecisionMap, type DraftDecision } from "@/lib/imports/mapping";
import type { AssistSuggestion, SheetView } from "@/lib/imports/types";

export function MappingAssist({
  jobId,
  sheets,
  activeSheet,
  assist,
  reviews,
  decisions,
  busy,
  onSnapshot,
  onAccept,
  onReject,
  onJump,
}: {
  jobId: string;
  sheets: SheetView[];
  activeSheet: string;
  assist: AssistSnapshot;
  reviews: ProposalReviewMap;
  decisions: DecisionMap;
  busy: boolean;
  onSnapshot: (snapshot: AssistSnapshot) => void;
  onAccept: (sheetName: string, sourceField: string, decision: DraftDecision, key: string) => void;
  onReject: (key: string) => void;
  onJump: (sheetName: string, columnIndex: number) => void;
}) {
  const [requesting, setRequesting] = useState(false);
  const [requestError, setRequestError] = useState<string | null>(null);
  const requestingRef = useRef(false);
  const unassigned = unassignedSheets(sheets);
  const run = assist.phase === "run" ? assist.run : null;
  const requestLocked = requesting || busy || assist.phase === "locked";

  async function requestAssist() {
    if (requestingRef.current) return;
    requestingRef.current = true;
    setRequesting(true);
    setRequestError(null);
    try {
      const response = await fetch(`/api/relay/imports/${jobId}/mapping-assist`, {
        method: "POST",
        headers: { Accept: "application/json", "Content-Type": "application/json" },
        body: JSON.stringify({ refresh: false }),
        cache: "no-store",
        signal: AbortSignal.timeout(120_000),
      });
      let body: unknown = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      const snapshot = assistSnapshotFrom(response.status, body);
      if (snapshot.phase === "error") {
        setRequestError(snapshot.message);
        return;
      }
      onSnapshot(snapshot);
    } catch (error) {
      const timedOut = error instanceof Error && (error.name === "TimeoutError" || error.name === "AbortError");
      setRequestError(
        timedOut ? "The workspace service took too long to respond." : "The workspace service could not be reached.",
      );
    } finally {
      requestingRef.current = false;
      setRequesting(false);
    }
  }

  return (
    <section aria-labelledby="mapping-assist-heading" aria-busy={requesting} className="rounded-xl border border-card-border bg-card p-4 shadow-sm sm:p-5">
      <div className="flex flex-col gap-4">
        <div className="flex flex-col gap-2">
          <h3 id="mapping-assist-heading" className="text-h4 text-card-foreground">
            AI assistance
          </h3>
          <p className="max-w-3xl text-body-sm text-muted-foreground">
            Request suggestions for columns on classified sheets. Each proposal needs your review. Accepting one copies it into the draft on this page. Nothing is saved until you confirm the mapping.
          </p>
          <p className="max-w-3xl text-body-sm text-muted-foreground">
            Accept and reject choices stay in this page. Refreshing loads the stored assistance run again and clears those choices. The run is saved by the workspace service. Your review of it is not.
          </p>
        </div>

        {unassigned.length > 0 ? (
          <p className="max-w-3xl text-body-sm text-foreground">
            AI assistance is unavailable for {sheetList(unassigned.map((sheet) => sheet.name))} because no canonical entity was assigned. Custom and Ignore stay available on {unassigned.length === 1 ? "that sheet" : "those sheets"}. A workbook request can still assist classified sheets.
          </p>
        ) : null}

        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <button
            type="button"
            className={cn(primaryActionClass, "w-full sm:w-auto disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground")}
            disabled={requestLocked}
            onClick={() => void requestAssist()}
          >
            {requesting ? "Requesting AI suggestions" : "Request AI suggestions"}
          </button>
          {requesting ? (
            <p className="text-body-sm text-muted-foreground" role="status">
              Waiting for the assistance response.
            </p>
          ) : null}
        </div>

        {requestError ? (
          <p className="rounded-lg border border-danger-border bg-danger-subtle px-3 py-3 text-body-sm text-foreground" role="alert">
            {requestError}
          </p>
        ) : null}

        <AssistStatus assist={assist} />

        {run ? (
          <ProposalList
            sheets={sheets}
            activeSheet={activeSheet}
            suggestions={run.suggestions}
            status={run.status}
            failureCode={run.failure_code}
            reviews={reviews}
            decisions={decisions}
            busy={busy || requesting}
            onAccept={onAccept}
            onReject={onReject}
            onJump={onJump}
          />
        ) : null}
      </div>
    </section>
  );
}

function AssistStatus({ assist }: { assist: AssistSnapshot }) {
  if (assist.phase === "absent") {
    return <p className="text-body-sm text-muted-foreground">No assistance run is stored for this import.</p>;
  }
  if (assist.phase === "disabled") {
    return (
      <p className="rounded-lg border border-border bg-surface-secondary px-3 py-3 text-body-sm text-foreground">
        AI assistance is not enabled for this backend configuration. {assist.message}
      </p>
    );
  }
  if (assist.phase === "locked") {
    return (
      <p className="rounded-lg border border-border bg-surface-secondary px-3 py-3 text-body-sm text-foreground">
        {assist.message}
      </p>
    );
  }
  if (assist.phase === "error") {
    return (
      <p className="rounded-lg border border-danger-border bg-danger-subtle px-3 py-3 text-body-sm text-foreground" role="alert">
        {assist.message}
      </p>
    );
  }
  const run = assist.run;
  const fallback = run.status === "fallback";
  const completed = run.status === "completed" && run.failure_code === null;
  return (
    <div className="flex flex-col gap-3">
      <p
        className={cn(
          "rounded-lg border px-3 py-3 text-body-sm text-foreground",
          fallback ? "border-warning-border bg-warning-subtle" : "border-border bg-surface-secondary",
        )}
        role="status"
      >
        {fallback
          ? failureCodeText(run.failure_code ?? "fallback")
          : completed
            ? run.suggestions.length > 0
              ? "Assistance completed. These proposals are awaiting your review. They are not confirmed mappings."
              : "Assistance completed and returned no proposals."
            : `Assistance status ${run.status}.`}
        {run.reused ? " The stored run was reused, so no new model request was made." : ""}
        {run.current ? "" : " This run is no longer current for the workbook."}
      </p>
      {run.latest_attempt ? (
        <p className="text-body-sm text-foreground">
          A later attempt {run.latest_attempt.attempt_number} has status {run.latest_attempt.status}
          {run.latest_attempt.failure_code ? `: ${failureCodeText(run.latest_attempt.failure_code)}` : ""}. The proposals
          below are from attempt {run.attempt_number}.
        </p>
      ) : null}
      <details className="text-body-sm text-foreground">
        <summary className="cursor-pointer text-body-sm text-foreground">Run details</summary>
        <dl className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Fact label="Status" value={run.status} />
          <Fact label="Failure code" value={run.failure_code ?? "None"} />
          <Fact label="Provider" value={run.provider || "Empty"} />
          <Fact label="Model" value={run.model || "Empty"} />
          <Fact label="Prompt version" value={run.prompt_version || "Empty"} />
          <Fact label="Attempt" value={String(run.attempt_number)} />
          <Fact label="Current" value={run.current ? "Yes" : "No"} />
          <Fact label="Reused" value={run.reused ? "Yes" : "No"} />
          <Fact label="Schema version" value={run.schema_version} />
          <Fact label="Run id" value={run.run_id} />
          <Fact label="Saved profile" value={run.saved_profile_id ?? "None"} />
          <Fact label="Saved profile version" value={run.saved_profile_version === null ? "None" : String(run.saved_profile_version)} />
          <Fact label="Context hash" value={run.context_sha256} />
          <Fact label="Structural fingerprint" value={run.structural_fingerprint} />
        </dl>
      </details>
    </div>
  );
}

function ProposalList({
  sheets,
  activeSheet,
  suggestions,
  status,
  failureCode,
  reviews,
  decisions,
  busy,
  onAccept,
  onReject,
  onJump,
}: {
  sheets: SheetView[];
  activeSheet: string;
  suggestions: AssistSuggestion[];
  status: string;
  failureCode: string | null;
  reviews: ProposalReviewMap;
  decisions: DecisionMap;
  busy: boolean;
  onAccept: (sheetName: string, sourceField: string, decision: DraftDecision, key: string) => void;
  onReject: (key: string) => void;
  onJump: (sheetName: string, columnIndex: number) => void;
}) {
  const active = sheets.find((sheet) => sheet.name === activeSheet);
  const activeProposals = proposalsForSheet(suggestions, activeSheet);
  const groups = groupProposals(suggestions, sheets);

  return (
    <div className="flex flex-col gap-4">
      <h4 className="text-label text-muted-foreground uppercase">Proposals</h4>
      {status === "fallback" && failureCode === "provider_not_configured" ? (
        <p className="text-body-sm text-foreground">
          This result is a provider fallback. It is separate from a completed model run.
        </p>
      ) : null}
      {active && !active.classified_entity && activeProposals.length === 0 ? (
        <p className="text-body-sm text-foreground">
          No AI proposal was returned for {active.name}. AI assistance is unavailable for this sheet because no canonical entity was assigned.
        </p>
      ) : null}
      {active && active.classified_entity && suggestions.length > 0 && activeProposals.length === 0 ? (
        <p className="text-body-sm text-muted-foreground">No AI proposal was returned for {active.name}.</p>
      ) : null}
      {suggestions.length === 0 ? (
        <p className="text-body-sm text-muted-foreground">The assistance response includes no proposals.</p>
      ) : (
        groups.map((group) => (
          <div key={group.name} className="flex flex-col gap-3">
            <h5 className="text-body text-foreground">{group.name}</h5>
            {group.items.map((suggestion) => (
              <ProposalCard
                key={proposalKey(suggestion)}
                sheets={sheets}
                suggestion={suggestion}
                review={reviews[proposalKey(suggestion)]}
                decision={getDecision(decisions, suggestion.sheet_name, suggestion.source_field)}
                busy={busy}
                onAccept={onAccept}
                onReject={onReject}
                onJump={onJump}
              />
            ))}
          </div>
        ))
      )}
    </div>
  );
}

function ProposalCard({
  sheets,
  suggestion,
  review,
  decision,
  busy,
  onAccept,
  onReject,
  onJump,
}: {
  sheets: SheetView[];
  suggestion: AssistSuggestion;
  review: "accepted" | "rejected" | undefined;
  decision: DraftDecision | undefined;
  busy: boolean;
  onAccept: (sheetName: string, sourceField: string, decision: DraftDecision, key: string) => void;
  onReject: (key: string) => void;
  onJump: (sheetName: string, columnIndex: number) => void;
}) {
  const key = proposalKey(suggestion);
  const represented = representProposal(suggestion, sheets);
  const applicable = "decision" in represented ? represented : null;
  const needsReplace = applicable !== null && decision !== undefined && !sameDraft(decision, applicable.decision);
  const diverged = review === "accepted" && applicable !== null && decision !== undefined && !sameDraft(decision, applicable.decision);
  const columnIndex = columnIndexFor(sheets, suggestion);
  const replaceId = `assist-replace-${key.replaceAll("\u0000", "-")}`;

  return (
    <article className="rounded-lg border border-border bg-surface-secondary px-4 py-3">
      <p className="text-caption text-muted-foreground uppercase">AI proposal · not a confirmed mapping</p>
      <h6 className="mt-2 break-words text-body text-foreground">
        {suggestion.sheet_name} · {suggestion.source_field}
      </h6>
      <p className="mt-1 break-all text-mono text-foreground">
        {suggestion.canonical_entity}.{suggestion.canonical_field}
      </p>
      <dl className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Fact label="Sheet" value={suggestion.sheet_name} />
        <Fact label="Source column" value={suggestion.source_field} />
        <Fact label="Canonical entity" value={suggestion.canonical_entity} />
        <Fact label="Canonical field" value={entityLabel(suggestion.canonical_field)} />
        <Fact label="Suggestion kind" value={suggestion.suggestion_kind} />
        <Fact label="Disposition" value={dispositionLabel(suggestion.disposition)} />
        <Fact label="Review rank" value={formatReviewRank(suggestion.confidence)} />
        <Fact label="Model confidence" value={formatReviewRank(suggestion.model_confidence)} />
        <Fact label="Review required" value={suggestion.review_required ? "Yes" : "No"} />
        <Fact label="Current" value={suggestion.current ? "Yes" : "No"} />
        <Fact label="Origin" value={originText(suggestion.origin)} />
      </dl>
      {suggestion.alternatives.length > 0 ? (
        <div className="mt-3">
          <h6 className="text-label text-muted-foreground uppercase">Alternatives</h6>
          <ul className="mt-2 flex flex-col gap-2">
            {suggestion.alternatives.map((alternative) => (
              <li key={`${alternative.canonical_field}-${alternative.reason}`} className="text-body-sm text-foreground">
                <span className="break-all text-mono">{alternative.canonical_field}</span>
                {alternative.reason ? ` — ${alternative.reason}` : ""}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {!suggestion.current ? (
        <p className="mt-3 text-body-sm text-foreground">The backend marked this proposal as not current.</p>
      ) : null}
      {"blocked" in represented ? (
        <p className="mt-3 text-body-sm text-foreground">{represented.blocked}</p>
      ) : (
        <p className="mt-3 text-body-sm text-foreground">{represented.note}</p>
      )}
      {needsReplace && decision ? (
        <p id={replaceId} className="mt-3 text-body-sm text-foreground">
          This column already has a decision: {draftSummary(decision)}. Replacing it discards that decision and uses the proposal.
        </p>
      ) : null}
      {review === "accepted" ? (
        <p className="mt-3 text-body-sm text-foreground">Accepted as a draft on this page. Confirmation has not been sent.</p>
      ) : null}
      {review === "rejected" ? (
        <p className="mt-3 text-body-sm text-foreground">Rejected in this page. The column decision was left unchanged.</p>
      ) : null}
      {diverged ? (
        <p className="mt-3 text-body-sm text-foreground">
          The draft on this column no longer matches the proposal. Confirmation uses the draft.
        </p>
      ) : null}
      <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:flex-wrap">
        {columnIndex !== null ? (
          <button type="button" className={cn(secondaryActionClass, "w-full sm:w-auto")} onClick={() => onJump(suggestion.sheet_name, columnIndex)}>
            Show column
          </button>
        ) : null}
        {applicable && (review !== "accepted" || diverged) ? (
          <button
            type="button"
            className={cn(secondaryActionClass, "w-full sm:w-auto disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground")}
            disabled={busy}
            aria-describedby={needsReplace ? replaceId : undefined}
            onClick={() => onAccept(suggestion.sheet_name, suggestion.source_field, applicable.decision, key)}
          >
            {needsReplace ? `Replace decision for ${suggestion.source_field}` : `Accept proposal for ${suggestion.source_field}`}
          </button>
        ) : null}
        <button
          type="button"
          className={cn(secondaryActionClass, "w-full sm:w-auto disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground")}
          disabled={busy || review === "rejected"}
          aria-pressed={review === "rejected"}
          onClick={() => onReject(key)}
        >
          {review === "rejected" ? `Rejected ${suggestion.source_field}` : `Reject proposal for ${suggestion.source_field}`}
        </button>
      </div>
    </article>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-caption text-muted-foreground">{label}</dt>
      <dd className="mt-1 break-all text-body-sm text-foreground">{value}</dd>
    </div>
  );
}

function groupProposals(suggestions: AssistSuggestion[], sheets: SheetView[]): { name: string; items: AssistSuggestion[] }[] {
  const order: string[] = [];
  for (const sheet of sheets) {
    if (!order.includes(sheet.name)) order.push(sheet.name);
  }
  for (const suggestion of suggestions) {
    if (!order.includes(suggestion.sheet_name)) order.push(suggestion.sheet_name);
  }
  return order
    .map((name) => ({ name, items: suggestions.filter((suggestion) => suggestion.sheet_name === name) }))
    .filter((group) => group.items.length > 0);
}

function sheetList(names: string[]): string {
  if (names.length <= 1) return names[0] ?? "";
  if (names.length === 2) return `${names[0]} and ${names[1]}`;
  return `${names.slice(0, -1).join(", ")}, and ${names[names.length - 1]}`;
}

function columnIndexFor(sheets: SheetView[], suggestion: AssistSuggestion): number | null {
  const sheet = sheets.find((item) => item.name === suggestion.sheet_name);
  if (!sheet) return null;
  const index = sheet.columns.findIndex((column) => column.source_name === suggestion.source_field);
  return index >= 0 ? index : null;
}
