import { detailFromBody } from "@/lib/api/errors";
import { dispositionLabel, entityLabel, originLabel } from "@/lib/imports/format";
import type { CanonicalOption, DraftDecision } from "@/lib/imports/mapping";
import { parseMappingAssist } from "@/lib/imports/parse";
import type { AssistSuggestion, MappingAssist, SheetView } from "@/lib/imports/types";

export type AssistSnapshot =
  | { phase: "absent" }
  | { phase: "disabled"; message: string }
  | { phase: "locked"; message: string }
  | { phase: "error"; code: string; message: string }
  | { phase: "run"; run: MappingAssist };

export type ProposalMark = "accepted" | "rejected";

export type ProposalReviewMap = Record<string, ProposalMark | undefined>;

export type RepresentedProposal = {
  decision: DraftDecision;
  note: string;
};

const STORED_DISPOSITIONS = new Set(["map", "custom", "ignore"]);

const FAILURE_TEXT: Record<string, string> = {
  provider_not_configured:
    "Assistance ran, and no AI provider was configured. No model proposals were produced.",
  provider_timeout: "Mapping assistance timed out.",
  provider_unavailable: "Mapping assistance is unavailable.",
  provider_auth_failed: "Mapping assistance is not authorized.",
  invalid_model_output: "The mapping model returned an unusable response.",
  content_filter: "The mapping model response was filtered.",
  model_refusal: "The mapping model refused the request.",
  structured_output_unsupported: "Mapping assistance could not use structured output.",
};

export function assistSnapshotFrom(status: number, body: unknown): AssistSnapshot {
  if (status === 200) {
    const run = parseMappingAssist(body);
    if (!run) {
      return {
        phase: "error",
        code: "invalid_response",
        message: "The mapping assistance response was not recognised.",
      };
    }
    return { phase: "run", run };
  }
  const detail = detailFromBody(body);
  const code = detail?.code ?? "request_failed";
  const message = detail?.message ?? "The request could not be completed.";
  if (status === 404 && code === "assist_not_found") return { phase: "absent" };
  if (status === 409 && code === "assist_disabled") return { phase: "disabled", message };
  if (status === 409 && code === "mapping_locked") return { phase: "locked", message };
  return { phase: "error", code, message };
}

export function failureCodeText(code: string): string {
  return FAILURE_TEXT[code] ?? `Assistance recorded failure code ${code}.`;
}

export function proposalKey(suggestion: AssistSuggestion): string {
  return [suggestion.sheet_name, suggestion.source_field, suggestion.canonical_field, suggestion.disposition].join(
    "\u0000",
  );
}

export function unassignedSheets(sheets: SheetView[]): SheetView[] {
  return sheets.filter((sheet) => !sheet.classified_entity);
}

export function proposalsForSheet(suggestions: AssistSuggestion[], sheetName: string): AssistSuggestion[] {
  return suggestions.filter((suggestion) => suggestion.sheet_name === sheetName);
}

export function representProposal(suggestion: AssistSuggestion, sheets: SheetView[]): RepresentedProposal | { blocked: string } {
  const sheet = sheets.find((item) => item.name === suggestion.sheet_name);
  if (!sheet) {
    return { blocked: `Sheet ${suggestion.sheet_name} is not in this import, so this proposal cannot be applied.` };
  }
  const column = sheet.columns.find((item) => item.source_name === suggestion.source_field);
  if (!column) {
    return {
      blocked: `Column ${suggestion.source_field} is not on ${suggestion.sheet_name}, so this proposal cannot be applied.`,
    };
  }
  if (!STORED_DISPOSITIONS.has(suggestion.disposition)) {
    return {
      blocked: `Disposition ${suggestion.disposition} cannot be stored as a mapping decision.`,
    };
  }
  if (suggestion.disposition === "map") {
    if (!sheet.classified_entity) {
      return {
        blocked: `${sheet.name} has no classified entity, so this proposal cannot be applied as a canonical mapping.`,
      };
    }
    if (suggestion.canonical_entity !== sheet.classified_entity) {
      return {
        blocked: `This proposal targets ${suggestion.canonical_entity}, while ${sheet.name} is classified as ${sheet.classified_entity}. It cannot be applied.`,
      };
    }
    if (suggestion.canonical_field.trim() === "") {
      return { blocked: "This proposal does not name a canonical field, so it cannot be applied." };
    }
    return {
      decision: { disposition: "map", canonicalField: suggestion.canonical_field },
      note: `Accepting copies ${suggestion.canonical_entity}.${suggestion.canonical_field} into the draft for ${suggestion.source_field}. You can change that draft before confirming.`,
    };
  }
  if (suggestion.disposition === "custom") {
    return {
      decision: { disposition: "custom" },
      note: `Accepting keeps ${suggestion.source_field} as a custom attribute. The proposal names ${suggestion.canonical_entity}.${suggestion.canonical_field}, and its disposition is custom, so that field is not mapped.`,
    };
  }
  return {
    decision: { disposition: "ignore" },
    note: `Accepting ignores ${suggestion.source_field}.`,
  };
}

export function sameDraft(left: DraftDecision | undefined, right: DraftDecision): boolean {
  if (!left || left.disposition !== right.disposition) return false;
  if (left.disposition === "map" && right.disposition === "map") return left.canonicalField === right.canonicalField;
  return true;
}

export function draftSummary(decision: DraftDecision): string {
  if (decision.disposition === "map") {
    return decision.canonicalField.trim()
      ? `Map to ${entityLabel(decision.canonicalField)}`
      : "Map, with no canonical field chosen";
  }
  return dispositionLabel(decision.disposition);
}

export function withAssistFields(
  options: CanonicalOption[],
  entity: string | null,
  suggestions: AssistSuggestion[],
  reviews: ProposalReviewMap,
): CanonicalOption[] {
  if (!entity) return options;
  const fields = new Map(options.map((option) => [option.field, option]));
  for (const suggestion of suggestions) {
    if (reviews[proposalKey(suggestion)] !== "accepted") continue;
    if (suggestion.disposition !== "map" || suggestion.canonical_entity !== entity) continue;
    const field = suggestion.canonical_field.trim();
    if (!field || fields.has(field)) continue;
    fields.set(field, { entity, field });
  }
  return [...fields.values()].sort((left, right) => left.field.localeCompare(right.field));
}

export function originText(origin: string | null): string {
  if (!origin) return "None recorded";
  return originLabel(origin);
}
