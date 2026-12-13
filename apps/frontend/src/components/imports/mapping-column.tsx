"use client";

import { useId } from "react";
import { CanonicalFieldSelect } from "@/components/imports/canonical-field-select";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import { cn } from "@/lib/cn";
import {
  dispositionLabel,
  entityLabel,
  formatReviewRank,
  reviewBandLabel,
} from "@/lib/imports/format";
import {
  decisionFromSuggestion,
  decisionsMatch,
  suggestionApplies,
  type CanonicalOption,
  type DraftDecision,
} from "@/lib/imports/mapping";
import type { ColumnProfile, Suggestion } from "@/lib/imports/types";
import { formatCount } from "@/lib/overview/format";

const CHOICES = [
  {
    disposition: "map",
    title: "Map",
    help: "Send this column to one canonical field.",
  },
  {
    disposition: "custom",
    title: "Custom",
    help: "Keep the source values as a custom attribute. The uploaded file is not changed.",
  },
  {
    disposition: "ignore",
    title: "Ignore",
    help: "Leave this column out of the mapping. The uploaded file is not changed.",
  },
] as const;

const BAND_CLASS = {
  high: "border-success-border bg-success-subtle text-success",
  medium: "border-warning-border bg-warning-subtle text-warning",
  low: "border-border bg-muted text-muted-foreground",
} as const;

export function MappingColumn({
  id,
  column,
  entity,
  suggestions,
  options,
  decision,
  duplicateSources,
  disabled,
  onDisposition,
  onField,
  onAccept,
}: {
  id: string;
  column: ColumnProfile;
  entity: string | null;
  suggestions: Suggestion[];
  options: CanonicalOption[];
  decision: DraftDecision | undefined;
  duplicateSources: string[];
  disabled: boolean;
  onDisposition: (disposition: "map" | "custom" | "ignore") => void;
  onField: (field: string) => void;
  onAccept: (suggestion: Suggestion) => void;
}) {
  const radioName = useId();
  const fieldId = useId();
  const duplicateId = useId();
  const mapDisabled = disabled || options.length === 0;
  const primary = suggestions[0];
  const alternatives = suggestions.slice(1);
  const samples = column.sample_values.length > 0 ? column.sample_values.join(", ") : "None";

  return (
    <article
      id={id}
      tabIndex={-1}
      className={cn(
        "scroll-mt-24 rounded-xl border bg-card p-4 shadow-sm sm:p-5",
        duplicateSources.length > 0 ? "border-danger-border" : "border-card-border",
      )}
    >
      <div className="flex flex-col gap-4">
        <div className="flex flex-col gap-3">
          <div className="min-w-0">
            <h3 className="break-words text-body text-foreground">{column.source_name}</h3>
            <p className="mt-1 text-body-sm text-muted-foreground">{decisionText(decision)}</p>
          </div>
          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
            <Fact label="Ordinal" value={String(column.ordinal)} />
            <Fact label="Inferred type" value={column.inferred_type ?? "Unknown"} />
            <Fact label="Nulls" value={formatCount(column.null_count)} />
            <Fact label="Distinct" value={formatCount(column.distinct_count)} />
            <Fact label="Samples" value={samples} />
          </dl>
        </div>

        <SuggestionBlock
          suggestion={primary}
          alternatives={alternatives}
          entity={entity}
          decision={decision}
          disabled={disabled}
          onAccept={onAccept}
        />

        <fieldset className="min-w-0" disabled={disabled}>
          <legend className="text-label text-muted-foreground uppercase">Decision</legend>
          <div className="mt-3 flex flex-col gap-3">
            {CHOICES.map((choice) => {
              const choiceDisabled = choice.disposition === "map" ? mapDisabled : disabled;
              return (
                <label key={choice.disposition} className={cn("flex items-start gap-3", choiceDisabled && "text-muted-foreground")}>
                  <input
                    className="mt-1"
                    type="radio"
                    name={radioName}
                    value={choice.disposition}
                    checked={decision?.disposition === choice.disposition}
                    disabled={choiceDisabled}
                    onChange={() => onDisposition(choice.disposition)}
                  />
                  <span>
                    <span className={cn("block text-body", choiceDisabled ? "text-muted-foreground" : "text-foreground")}>{choice.title}</span>
                    <span className="block text-body-sm text-muted-foreground">{choice.help}</span>
                  </span>
                </label>
              );
            })}
          </div>
          {options.length === 0 ? (
            <p className="mt-3 text-body-sm text-muted-foreground">
              {entity
                ? `No canonical field was suggested for ${entityLabel(entity)}, so Map is unavailable.`
                : "This sheet has no classified entity, so Map is unavailable."}
            </p>
          ) : null}
        </fieldset>

        {decision?.disposition === "map" ? (
          <CanonicalFieldSelect
            id={fieldId}
            value={decision.canonicalField}
            options={options}
            disabled={disabled}
            invalid={decision.canonicalField.trim() === "" || duplicateSources.length > 0}
            describedBy={duplicateSources.length > 0 ? duplicateId : undefined}
            onChange={onField}
          />
        ) : null}
        {duplicateSources.length > 0 ? (
          <p id={duplicateId} className="text-body-sm text-danger">
            {decision?.disposition === "map" ? decision.canonicalField : "This field"} is also mapped from{" "}
            {duplicateSources.join(", ")}. Each canonical field can be used once on this sheet.
          </p>
        ) : null}
      </div>
    </article>
  );
}

function SuggestionBlock({
  suggestion,
  alternatives,
  entity,
  decision,
  disabled,
  onAccept,
}: {
  suggestion: Suggestion | undefined;
  alternatives: Suggestion[];
  entity: string | null;
  decision: DraftDecision | undefined;
  disabled: boolean;
  onAccept: (suggestion: Suggestion) => void;
}) {
  if (!suggestion) {
    return <p className="text-body-sm text-muted-foreground">No suggestion for this column.</p>;
  }
  const canonical = suggestion.disposition === "map" && suggestion.canonical_field;
  return (
    <div className="rounded-lg border border-border bg-surface-secondary px-4 py-3">
      <h4 className="text-label text-muted-foreground uppercase">Suggestion</h4>
      <p className="mt-2 text-body text-foreground">
        {canonical
          ? `Suggested canonical field: ${entityLabel(suggestion.canonical_field ?? "")}`
          : "No canonical field was suggested."}
      </p>
      {canonical ? (
        <p className="mt-1 break-all text-mono text-foreground">
          {suggestion.canonical_entity ?? entity ?? "entity"}.{suggestion.canonical_field}
        </p>
      ) : (
        <p className="mt-1 text-body-sm text-muted-foreground">
          Suggested decision: {dispositionLabel(suggestion.disposition)}
        </p>
      )}
      <p className="mt-2 flex flex-wrap items-center gap-2 text-body-sm text-foreground">
        <span>Review rank {formatReviewRank(suggestion.confidence)}</span>
        <Band band={suggestion.review_band} />
      </p>
      {suggestion.explanation.length > 0 ? (
        <ul className="mt-2 flex flex-col gap-1">
          {suggestion.explanation.map((line, index) => (
            <li key={`${index}-${line}`} className="text-body-sm text-foreground">
              {line}
            </li>
          ))}
        </ul>
      ) : null}
      <SuggestionAction suggestion={suggestion} entity={entity} decision={decision} disabled={disabled} onAccept={onAccept} />
      {alternatives.length > 0 ? (
        <ul className="mt-3 flex flex-col gap-2 border-t border-border pt-3">
          {alternatives.map((alternative, index) => (
            <li key={`${alternative.disposition}-${alternative.canonical_field ?? "none"}-${index}`} className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <span className="text-body-sm text-foreground">
                {alternativeLabel(alternative)} · Review rank {formatReviewRank(alternative.confidence)}
              </span>
              <SuggestionAction
                suggestion={alternative}
                entity={entity}
                decision={decision}
                disabled={disabled}
                onAccept={onAccept}
                compact
              />
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function SuggestionAction({
  suggestion,
  entity,
  decision,
  disabled,
  onAccept,
  compact = false,
}: {
  suggestion: Suggestion;
  entity: string | null;
  decision: DraftDecision | undefined;
  disabled: boolean;
  onAccept: (suggestion: Suggestion) => void;
  compact?: boolean;
}) {
  if (!suggestionApplies(suggestion, entity) || !decisionFromSuggestion(suggestion)) {
    return <p className="mt-2 text-body-sm text-muted-foreground">This suggestion cannot be applied on this sheet.</p>;
  }
  if (decisionsMatch(decision, suggestion)) {
    return <p className="mt-2 text-body-sm text-foreground">Suggestion accepted</p>;
  }
  return (
    <button
      type="button"
      className={cn(
        secondaryActionClass,
        "disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground",
        compact ? "self-start" : "mt-3",
      )}
      disabled={disabled}
      onClick={() => onAccept(suggestion)}
    >
      {compact ? "Use this suggestion" : "Accept suggestion"}
    </button>
  );
}

function Band({ band }: { band: string }) {
  const label = reviewBandLabel(band);
  if (!label) return null;
  const tone = band === "high" || band === "medium" || band === "low" ? band : "low";
  return <span className={cn("inline-flex rounded-md border px-2 py-0.5 text-caption", BAND_CLASS[tone])}>{label}</span>;
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-caption text-muted-foreground">{label}</dt>
      <dd className="mt-1 break-words text-body-sm text-foreground">{value}</dd>
    </div>
  );
}

function decisionText(decision: DraftDecision | undefined): string {
  if (!decision) return "No decision yet";
  if (decision.disposition === "map") {
    return decision.canonicalField
      ? `Decision: Map to ${entityLabel(decision.canonicalField)}`
      : "Decision: Map, canonical field not chosen";
  }
  return `Decision: ${dispositionLabel(decision.disposition)}`;
}

function alternativeLabel(suggestion: Suggestion): string {
  if (suggestion.disposition === "map" && suggestion.canonical_field) {
    return entityLabel(suggestion.canonical_field);
  }
  return dispositionLabel(suggestion.disposition);
}
