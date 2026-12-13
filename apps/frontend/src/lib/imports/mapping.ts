import type { SheetView, Suggestion, SuggestionList } from "@/lib/imports/types";

export type MappingMode = "edit" | "confirmed" | "locked" | "unavailable";

export type DraftDecision =
  | { disposition: "map"; canonicalField: string }
  | { disposition: "custom" }
  | { disposition: "ignore" };

export type DecisionMap = Record<string, Record<string, DraftDecision> | undefined>;

export type CanonicalOption = {
  entity: string;
  field: string;
};

export type ReviewIssue = {
  sheetName: string;
  sourceField: string;
  columnIndex: number;
  message: string;
};

export type DuplicateDestination = {
  sheetName: string;
  canonicalField: string;
  sourceFields: string[];
};

export type MappingReview = {
  sheetCount: number;
  columnCount: number;
  mapped: number;
  custom: number;
  ignored: number;
  unresolved: number;
  duplicates: DuplicateDestination[];
  issues: ReviewIssue[];
  ready: boolean;
};

export type ConfirmationDecision = {
  sheet_name: string;
  source_field: string;
  disposition: "map" | "custom" | "ignore";
  canonical_field?: string;
};

export type ConfirmationPayload = {
  allow_partial: false;
  decisions: ConfirmationDecision[];
};

export function mappingMode(status: string): MappingMode {
  if (status === "received" || status === "needs_review" || status === "failed") return "edit";
  if (status === "confirmed") return "confirmed";
  if (status === "committing" || status === "committed") return "locked";
  return "unavailable";
}

/** The sheet query is applied once, as the initial tab. An unknown name keeps the first sheet. */
export function initialMappingSheet(sheetNames: readonly string[], requested: string | null | undefined): string {
  if (requested && sheetNames.includes(requested)) return requested;
  return sheetNames[0] ?? "";
}

export function getDecision(decisions: DecisionMap, sheetName: string, sourceField: string): DraftDecision | undefined {
  return decisions[sheetName]?.[sourceField];
}

export function withDecision(
  decisions: DecisionMap,
  sheetName: string,
  sourceField: string,
  decision: DraftDecision,
): DecisionMap {
  return {
    ...decisions,
    [sheetName]: { ...decisions[sheetName], [sourceField]: decision },
  };
}

export function hasDraftDecisions(decisions: DecisionMap): boolean {
  return Object.values(decisions).some((sheet) => sheet !== undefined && Object.keys(sheet).length > 0);
}

export function suggestionsForSheet(list: SuggestionList, sheetName: string): Suggestion[] {
  return list.suggestions.find((group) => group.sheet_name === sheetName)?.suggestions ?? [];
}

export function columnSuggestions(suggestions: Suggestion[], sourceField: string): Suggestion[] {
  return suggestions
    .filter((suggestion) => suggestion.source_field === sourceField)
    .sort((left, right) => right.confidence - left.confidence || (left.canonical_field ?? "").localeCompare(right.canonical_field ?? ""));
}

export function hasAnySuggestion(list: SuggestionList): boolean {
  return list.suggestions.some((group) => group.suggestions.length > 0);
}

export function canonicalOptions(list: SuggestionList, entity: string | null): CanonicalOption[] {
  if (!entity) return [];
  const fields = new Map<string, CanonicalOption>();
  for (const group of list.suggestions) {
    for (const suggestion of group.suggestions) {
      if (suggestion.disposition !== "map" || !suggestion.canonical_field) continue;
      if (suggestion.canonical_entity !== entity) continue;
      if (!fields.has(suggestion.canonical_field)) {
        fields.set(suggestion.canonical_field, { entity, field: suggestion.canonical_field });
      }
    }
  }
  return [...fields.values()].sort((left, right) => left.field.localeCompare(right.field));
}

export function suggestionApplies(suggestion: Suggestion, entity: string | null): boolean {
  if (suggestion.disposition === "custom" || suggestion.disposition === "ignore") return true;
  if (suggestion.disposition !== "map" || !suggestion.canonical_field || !entity) return false;
  return suggestion.canonical_entity === entity;
}

/**
 * Fill decisions from the canonical suggestions.
 * When two columns claim one field, the column with that field's name keeps the map and the other becomes Custom.
 * A clash with no name match stays open. An existing complete decision is kept.
 */
export function withSuggestedDecisions(
  sheets: SheetView[],
  list: SuggestionList,
  decisions: DecisionMap,
): DecisionMap {
  const seeded = decisionsFromSuggestions(sheets, list);
  const next: DecisionMap = { ...decisions };
  for (const sheet of sheets) {
    const columns = seeded[sheet.name];
    if (!columns) continue;
    let sheetDecisions = next[sheet.name];
    for (const [sourceField, decision] of Object.entries(columns)) {
      if (isComplete(sheetDecisions?.[sourceField])) continue;
      sheetDecisions = { ...sheetDecisions, [sourceField]: decision };
    }
    if (sheetDecisions) next[sheet.name] = sheetDecisions;
  }
  return next;
}

export function pendingSuggestionCount(sheets: SheetView[], list: SuggestionList, decisions: DecisionMap): number {
  const seeded = decisionsFromSuggestions(sheets, list);
  let count = 0;
  for (const sheet of sheets) {
    const columns = seeded[sheet.name];
    if (!columns) continue;
    for (const sourceField of Object.keys(columns)) {
      if (!isComplete(getDecision(decisions, sheet.name, sourceField))) count += 1;
    }
  }
  return count;
}

function decisionsFromSuggestions(sheets: SheetView[], list: SuggestionList): DecisionMap {
  const candidates: Array<{ sheetName: string; sourceField: string; decision: DraftDecision; field: string | null }> = [];
  for (const sheet of sheets) {
    const suggestions = suggestionsForSheet(list, sheet.name);
    for (const column of sheet.columns) {
      const suggestion = columnSuggestions(suggestions, column.source_name).find((item) =>
        suggestionApplies(item, sheet.classified_entity),
      );
      if (!suggestion) continue;
      const decision = decisionFromSuggestion(suggestion);
      if (!decision) continue;
      candidates.push({
        sheetName: sheet.name,
        sourceField: column.source_name,
        decision,
        field: decision.disposition === "map" ? decision.canonicalField : null,
      });
    }
  }

  const claims = new Map<string, typeof candidates>();
  for (const candidate of candidates) {
    if (!candidate.field) continue;
    const key = `${candidate.sheetName}\u0000${candidate.field}`;
    const group = claims.get(key);
    if (group) group.push(candidate);
    else claims.set(key, [candidate]);
  }
  const demoted = new Set<typeof candidates[number]>();
  const blocked = new Set<typeof candidates[number]>();
  for (const group of claims.values()) {
    if (group.length < 2) continue;
    const exact = group.filter((candidate) => candidate.sourceField === candidate.field);
    if (exact.length !== 1) {
      for (const candidate of group) blocked.add(candidate);
      continue;
    }
    for (const candidate of group) {
      if (candidate !== exact[0]) demoted.add(candidate);
    }
  }

  const decisions: DecisionMap = {};
  for (const candidate of candidates) {
    if (blocked.has(candidate)) continue;
    decisions[candidate.sheetName] = {
      ...decisions[candidate.sheetName],
      [candidate.sourceField]: demoted.has(candidate) ? { disposition: "custom" } : candidate.decision,
    };
  }
  return decisions;
}

export function decisionFromSuggestion(suggestion: Suggestion): DraftDecision | null {
  if (suggestion.disposition === "map") {
    if (!suggestion.canonical_field) return null;
    return { disposition: "map", canonicalField: suggestion.canonical_field };
  }
  if (suggestion.disposition === "custom") return { disposition: "custom" };
  if (suggestion.disposition === "ignore") return { disposition: "ignore" };
  return null;
}

export function decisionsMatch(decision: DraftDecision | undefined, suggestion: Suggestion): boolean {
  const suggested = decisionFromSuggestion(suggestion);
  if (!decision || !suggested || decision.disposition !== suggested.disposition) return false;
  if (decision.disposition === "map" && suggested.disposition === "map") {
    return decision.canonicalField === suggested.canonicalField;
  }
  return true;
}

export function columnDomId(sheetIndex: number, columnIndex: number): string {
  return `mapping-column-${sheetIndex}-${columnIndex}`;
}

export function sheetDecisionCount(sheet: SheetView, decisions: DecisionMap): { done: number; total: number } {
  let done = 0;
  for (const column of sheet.columns) {
    if (isComplete(getDecision(decisions, sheet.name, column.source_name))) done += 1;
  }
  return { done, total: sheet.columns.length };
}

export function reviewMappings(sheets: SheetView[], decisions: DecisionMap): MappingReview {
  let mapped = 0;
  let custom = 0;
  let ignored = 0;
  let unresolved = 0;
  let columnCount = 0;
  const issues: ReviewIssue[] = [];
  const claims = new Map<string, { sheetName: string; canonicalField: string; sources: { source: string; columnIndex: number }[] }>();

  for (const sheet of sheets) {
    sheet.columns.forEach((column, columnIndex) => {
      columnCount += 1;
      const decision = getDecision(decisions, sheet.name, column.source_name);
      if (!decision || (decision.disposition === "map" && decision.canonicalField.trim() === "")) {
        unresolved += 1;
        issues.push({
          sheetName: sheet.name,
          sourceField: column.source_name,
          columnIndex,
          message:
            decision?.disposition === "map"
              ? `Choose a canonical field for ${column.source_name} on ${sheet.name}.`
              : `Choose a decision for ${column.source_name} on ${sheet.name}.`,
        });
        return;
      }
      if (decision.disposition === "custom") {
        custom += 1;
        return;
      }
      if (decision.disposition === "ignore") {
        ignored += 1;
        return;
      }
      mapped += 1;
      const key = `${sheet.name}\u0000${decision.canonicalField}`;
      const existing = claims.get(key);
      const source = { source: column.source_name, columnIndex };
      if (existing) existing.sources.push(source);
      else claims.set(key, { sheetName: sheet.name, canonicalField: decision.canonicalField, sources: [source] });
    });
  }

  const duplicates: DuplicateDestination[] = [];
  for (const claim of claims.values()) {
    if (claim.sources.length < 2) continue;
    duplicates.push({
      sheetName: claim.sheetName,
      canonicalField: claim.canonicalField,
      sourceFields: claim.sources.map((source) => source.source),
    });
    for (const source of claim.sources) {
      issues.push({
        sheetName: claim.sheetName,
        sourceField: source.source,
        columnIndex: source.columnIndex,
        message: `Canonical field ${claim.canonicalField} is already mapped on ${claim.sheetName}.`,
      });
    }
  }

  return {
    sheetCount: sheets.length,
    columnCount,
    mapped,
    custom,
    ignored,
    unresolved,
    duplicates,
    issues,
    ready: columnCount > 0 && unresolved === 0 && duplicates.length === 0,
  };
}

export function confirmationPayload(sheets: SheetView[], decisions: DecisionMap): ConfirmationPayload | null {
  if (!reviewMappings(sheets, decisions).ready) return null;
  const body: ConfirmationDecision[] = [];
  for (const sheet of sheets) {
    for (const column of sheet.columns) {
      const decision = getDecision(decisions, sheet.name, column.source_name);
      if (!decision || !isComplete(decision)) return null;
      if (decision.disposition === "map") {
        body.push({
          sheet_name: sheet.name,
          source_field: column.source_name,
          disposition: "map",
          canonical_field: decision.canonicalField,
        });
      } else {
        body.push({
          sheet_name: sheet.name,
          source_field: column.source_name,
          disposition: decision.disposition,
        });
      }
    }
  }
  return { allow_partial: false, decisions: body };
}

export function duplicateSources(
  review: MappingReview,
  sheetName: string,
  sourceField: string,
  canonicalField: string,
): string[] {
  const match = review.duplicates.find(
    (duplicate) =>
      duplicate.sheetName === sheetName &&
      duplicate.canonicalField === canonicalField &&
      duplicate.sourceFields.includes(sourceField),
  );
  if (!match) return [];
  return match.sourceFields.filter((field) => field !== sourceField);
}

function isComplete(decision: DraftDecision | undefined): boolean {
  if (!decision) return false;
  if (decision.disposition === "map") return decision.canonicalField.trim().length > 0;
  return true;
}
