import { detailFromBody } from "@/lib/api/errors";
import type { RankedDefinition } from "@/lib/imports/relationship-layout";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export type RelationshipValidationIssue = {
  code: string;
  severity: string;
  message: string;
};

export type RelationshipValidation = {
  valid: boolean;
  issues: RelationshipValidationIssue[];
};

export type RelationshipDefinition = {
  id: string;
  role: string;
  source_entity: string;
  source_field: string;
  target_entity: string;
  target_field: string;
  cardinality: string;
  fk_entity: string | null;
  fk_field: string | null;
  referenced_entity: string | null;
  referenced_field: string | null;
  dangling: string;
  status: string;
  origin: string;
  review_required: boolean;
  user_modified: boolean;
  confirmed_by: string | null;
  junction_entity: string | null;
  parent_definition_id: string | null;
  leg_definition_ids: string[];
  evidence: Record<string, unknown>;
  validation: RelationshipValidation;
};

export type RelationshipDefinitionList = {
  job_id: string;
  mapping_revision: number;
  schema_version: string;
  entity_order: string[];
  detected: boolean;
  definitions: RelationshipDefinition[];
};

export type RelationshipSummary = {
  job_id: string;
  mapping_revision: number;
  mapping_profile_id: string;
  schema_version: string;
  scope: string;
  resolved_count: number;
  missing_count: number;
  ambiguous_count: number;
  empty_count: number;
  target_absent_count: number;
  blocking_issue_count: number;
  warning_count: number;
  ready_for_import: boolean;
  dependency_order: string[];
  self_references: string[];
  entity_cycles: string[][];
  blocked_entities: string[];
};

export type ClassifiedSheet = {
  name: string;
  classified_entity: string | null;
};

export type CanvasEntity = {
  key: string;
  sheets: string[];
};

export type StrokeToken = "info" | "warning" | "success" | "muted" | "danger" | "primary";

export type RelationshipEdgeModel = {
  id: string;
  source: string;
  target: string;
  selectsId: string;
  cardinalityLabel: string;
  fieldLabel: string;
  via: string | null;
  includedInManyToMany: boolean;
  statusLabel: string;
  edited: boolean;
  sourceMark: string;
  targetMark: string;
  stroke: StrokeToken;
  dashed: boolean;
  invalid: boolean;
  issueMessage: string | null;
};

export type RelationshipCounts = {
  trusted: number;
  suggested: number;
  approved: number;
  invalid: number;
  mappingRevision: number;
};

export type RelationshipActionFailure = {
  ok: false;
  message: string;
};

export type RelationshipActionSuccess<T> = {
  ok: true;
  data: T;
};

export function parseRelationshipDefinitionList(value: unknown): RelationshipDefinitionList | null {
  if (!isRecord(value) || !UUID.test(stringOf(value.job_id) ?? "")) return null;
  const mappingRevision = numberOf(value.mapping_revision);
  const schemaVersion = stringOf(value.schema_version);
  const entityOrder = stringArray(value.entity_order);
  if (mappingRevision === null || schemaVersion === null || entityOrder === null || typeof value.detected !== "boolean") {
    return null;
  }
  const definitions: RelationshipDefinition[] = [];
  if (!Array.isArray(value.definitions)) return null;
  for (const item of value.definitions) {
    const definition = parseDefinition(item);
    if (!definition) return null;
    definitions.push(definition);
  }
  return {
    job_id: value.job_id as string,
    mapping_revision: mappingRevision,
    schema_version: schemaVersion,
    entity_order: entityOrder,
    detected: value.detected,
    definitions,
  };
}

export function parseRelationshipSummary(value: unknown): RelationshipSummary | null {
  if (!isRecord(value) || !UUID.test(stringOf(value.job_id) ?? "")) return null;
  if (!UUID.test(stringOf(value.mapping_profile_id) ?? "")) return null;
  const mappingRevision = numberOf(value.mapping_revision);
  const schemaVersion = stringOf(value.schema_version);
  const scope = stringOf(value.scope);
  const resolved = numberOf(value.resolved_count);
  const missing = numberOf(value.missing_count);
  const ambiguous = numberOf(value.ambiguous_count);
  const empty = numberOf(value.empty_count);
  const targetAbsent = numberOf(value.target_absent_count);
  const blocking = numberOf(value.blocking_issue_count);
  const warnings = numberOf(value.warning_count);
  const dependencyOrder = stringArray(value.dependency_order);
  const selfReferences = stringArray(value.self_references);
  const blocked = stringArray(value.blocked_entities);
  const cycles = stringMatrix(value.entity_cycles);
  if (
    mappingRevision === null ||
    schemaVersion === null ||
    scope === null ||
    resolved === null ||
    missing === null ||
    ambiguous === null ||
    empty === null ||
    targetAbsent === null ||
    blocking === null ||
    warnings === null ||
    typeof value.ready_for_import !== "boolean" ||
    dependencyOrder === null ||
    selfReferences === null ||
    blocked === null ||
    cycles === null
  ) {
    return null;
  }
  return {
    job_id: value.job_id as string,
    mapping_revision: mappingRevision,
    mapping_profile_id: value.mapping_profile_id as string,
    schema_version: schemaVersion,
    scope,
    resolved_count: resolved,
    missing_count: missing,
    ambiguous_count: ambiguous,
    empty_count: empty,
    target_absent_count: targetAbsent,
    blocking_issue_count: blocking,
    warning_count: warnings,
    ready_for_import: value.ready_for_import,
    dependency_order: dependencyOrder,
    self_references: selfReferences,
    entity_cycles: cycles,
    blocked_entities: blocked,
  };
}

export function canvasEntities(sheets: readonly ClassifiedSheet[]): CanvasEntity[] {
  const grouped = new Map<string, string[]>();
  for (const sheet of sheets) {
    const key = sheet.classified_entity;
    if (!key) continue;
    const names = grouped.get(key);
    if (names) names.push(sheet.name);
    else grouped.set(key, [sheet.name]);
  }
  return [...grouped.entries()].map(([key, names]) => ({ key, sheets: names }));
}

/** Definitions are ignored until detection has run, so the canvas cannot invent arrows. */
export function activeDefinitions(list: RelationshipDefinitionList): RelationshipDefinition[] {
  return list.detected ? list.definitions : [];
}

export function relationshipCounts(list: RelationshipDefinitionList): RelationshipCounts {
  const definitions = activeDefinitions(list);
  return {
    trusted: definitions.filter((definition) => definition.status === "trusted").length,
    suggested: definitions.filter((definition) => definition.status === "suggested").length,
    approved: definitions.filter((definition) => definition.status === "approved").length,
    invalid: definitions.filter((definition) => !definition.validation.valid).length,
    mappingRevision: list.mapping_revision,
  };
}

export function rejectedDefinitionCount(list: RelationshipDefinitionList): number {
  return activeDefinitions(list).filter((definition) => definition.status === "rejected").length;
}

/** Mirrors the resolve gate: suggested rows, invalid trusted or approved rows, and invalid rejected directs. */
export function relationshipResolveBlock(list: RelationshipDefinitionList): "suggested" | "invalid" | null {
  const definitions = activeDefinitions(list);
  if (definitions.some((definition) => definition.status === "suggested")) return "suggested";
  const invalid = definitions.some((definition) => {
    if (definition.validation.valid) return false;
    if (definition.status === "trusted" || definition.status === "approved") return true;
    return definition.status === "rejected" && definition.role === "direct";
  });
  return invalid ? "invalid" : null;
}

export function relationshipStatusLabel(status: string): string {
  if (status === "trusted") return "From registry";
  if (status === "suggested") return "Needs review";
  if (status === "approved") return "Approved by you";
  if (status === "rejected") return "Rejected";
  return status;
}

export function cardinalityLabel(cardinality: string): string {
  if (cardinality === "one_to_one") return "1:1";
  if (cardinality === "many_to_one") return "N:1";
  if (cardinality === "one_to_many") return "1:N";
  if (cardinality === "many_to_many") return "N:M";
  return cardinality;
}

export function multiplicityMarks(cardinality: string): { source: string; target: string } {
  if (cardinality === "one_to_one") return { source: "1", target: "1" };
  if (cardinality === "many_to_one") return { source: "N", target: "1" };
  if (cardinality === "one_to_many") return { source: "1", target: "N" };
  if (cardinality === "many_to_many") return { source: "N", target: "M" };
  return { source: "", target: "" };
}

export function strokeColor(token: StrokeToken): string {
  if (token === "info") return "var(--info)";
  if (token === "warning") return "var(--warning)";
  if (token === "success") return "var(--success)";
  if (token === "danger") return "var(--danger)";
  if (token === "primary") return "var(--primary)";
  return "var(--muted-foreground)";
}

export function layoutDefinitions(list: RelationshipDefinitionList): RankedDefinition[] {
  return activeDefinitions(list).map((definition) => ({
    role: definition.role,
    source_entity: definition.source_entity,
    target_entity: definition.target_entity,
    cardinality: definition.cardinality,
    fk_entity: definition.fk_entity,
    referenced_entity: definition.referenced_entity,
    junction_entity: definition.junction_entity,
  }));
}

export function relationshipEdgeModels(
  list: RelationshipDefinitionList,
  sheets: readonly ClassifiedSheet[],
  showRejected: boolean,
): RelationshipEdgeModel[] {
  const present = new Set(canvasEntities(sheets).map((entity) => entity.key));
  const definitions = activeDefinitions(list);
  const byId = new Map(definitions.map((definition) => [definition.id, definition]));
  const edges: RelationshipEdgeModel[] = [];
  for (const definition of definitions) {
    if (definition.status === "rejected" && !showRejected) continue;
    const adopted = definition.role === "junction_fk";
    const parent = adopted && definition.parent_definition_id ? byId.get(definition.parent_definition_id) : undefined;
    if (adopted && parent?.status === "rejected" && !showRejected) continue;
    const visual = adopted && parent ? parent : definition;
    const source = definition.source_entity;
    const target = definition.target_entity;
    if (!present.has(source) || !present.has(target)) continue;
    const cardinality = adopted ? "many_to_one" : definition.cardinality;
    const marks = multiplicityMarks(cardinality);
    const invalid = !visual.validation.valid;
    edges.push({
      id: definition.id,
      source,
      target,
      selectsId: adopted && parent ? parent.id : definition.id,
      cardinalityLabel: cardinalityLabel(cardinality),
      fieldLabel: `${definition.source_field} → ${definition.target_field}`,
      via: definition.role === "many_to_many" ? definition.junction_entity : null,
      includedInManyToMany: adopted,
      statusLabel: relationshipStatusLabel(visual.status),
      edited: visual.user_modified && visual.status !== "trusted",
      sourceMark: marks.source,
      targetMark: marks.target,
      stroke: statusStroke(visual.status, invalid),
      dashed: adopted || visual.status === "rejected",
      invalid,
      issueMessage: visual.validation.issues.find((issue) => issue.message.trim())?.message ?? null,
    });
  }
  return edges;
}

export async function requestRelationshipDefinitions(
  jobId: string,
  action: "detect" | "validate",
  mappingRevision: number,
): Promise<RelationshipActionSuccess<RelationshipDefinitionList> | RelationshipActionFailure> {
  return postJson(
    `/api/relay/imports/${encodeURIComponent(jobId)}/relationship-definitions/${action}`,
    { mapping_revision: mappingRevision },
    parseRelationshipDefinitionList,
    "The relationship definitions were not recognised.",
  );
}

export async function requestRelationshipResolution(
  jobId: string,
): Promise<RelationshipActionSuccess<RelationshipSummary> | RelationshipActionFailure> {
  return postJson(
    `/api/relay/imports/${encodeURIComponent(jobId)}/relationships`,
    undefined,
    parseRelationshipSummary,
    "The resolution summary was not recognised.",
  );
}

function statusStroke(status: string, invalid: boolean): StrokeToken {
  if (invalid) return "danger";
  if (status === "trusted") return "info";
  if (status === "suggested") return "warning";
  if (status === "approved") return "success";
  if (status === "rejected") return "muted";
  return "muted";
}

async function postJson<T>(
  path: string,
  body: unknown,
  parse: (value: unknown) => T | null,
  invalidMessage: string,
): Promise<RelationshipActionSuccess<T> | RelationshipActionFailure> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers:
        body === undefined
          ? { Accept: "application/json" }
          : { Accept: "application/json", "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
    });
  } catch {
    return { ok: false, message: "The workspace service could not be reached." };
  }
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    return { ok: false, message: detailFromBody(payload)?.message ?? "The request could not be completed." };
  }
  const data = parse(payload);
  if (!data) return { ok: false, message: invalidMessage };
  return { ok: true, data };
}

function parseDefinition(value: unknown): RelationshipDefinition | null {
  if (!isRecord(value) || !UUID.test(stringOf(value.id) ?? "")) return null;
  const role = stringOf(value.role);
  const sourceEntity = stringOf(value.source_entity);
  const sourceField = stringOf(value.source_field);
  const targetEntity = stringOf(value.target_entity);
  const targetField = stringOf(value.target_field);
  const cardinality = stringOf(value.cardinality);
  const dangling = stringOf(value.dangling);
  const status = stringOf(value.status);
  const origin = stringOf(value.origin);
  const fkEntity = stringOrNull(value.fk_entity);
  const fkField = stringOrNull(value.fk_field);
  const referencedEntity = stringOrNull(value.referenced_entity);
  const referencedField = stringOrNull(value.referenced_field);
  const confirmedBy = stringOrNull(value.confirmed_by);
  const junction = stringOrNull(value.junction_entity);
  const parent = stringOrNull(value.parent_definition_id);
  const validation = parseValidation(value.validation);
  const legs = uuidArray(value.leg_definition_ids);
  if (
    role === null ||
    sourceEntity === null ||
    sourceField === null ||
    targetEntity === null ||
    targetField === null ||
    cardinality === null ||
    dangling === null ||
    status === null ||
    origin === null ||
    fkEntity === undefined ||
    fkField === undefined ||
    referencedEntity === undefined ||
    referencedField === undefined ||
    confirmedBy === undefined ||
    junction === undefined ||
    parent === undefined ||
    typeof value.review_required !== "boolean" ||
    typeof value.user_modified !== "boolean" ||
    !validation ||
    !legs ||
    !isRecord(value.evidence)
  ) {
    return null;
  }
  if (parent !== null && !UUID.test(parent)) return null;
  return {
    id: value.id as string,
    role,
    source_entity: sourceEntity,
    source_field: sourceField,
    target_entity: targetEntity,
    target_field: targetField,
    cardinality,
    fk_entity: fkEntity,
    fk_field: fkField,
    referenced_entity: referencedEntity,
    referenced_field: referencedField,
    dangling,
    status,
    origin,
    review_required: value.review_required,
    user_modified: value.user_modified,
    confirmed_by: confirmedBy,
    junction_entity: junction,
    parent_definition_id: parent,
    leg_definition_ids: legs,
    evidence: value.evidence,
    validation,
  };
}

function parseValidation(value: unknown): RelationshipValidation | null {
  if (!isRecord(value) || typeof value.valid !== "boolean" || !Array.isArray(value.issues)) return null;
  const issues: RelationshipValidationIssue[] = [];
  for (const item of value.issues) {
    if (!isRecord(item) || typeof item.message !== "string") return null;
    issues.push({
      code: typeof item.code === "string" ? item.code : "",
      severity: typeof item.severity === "string" ? item.severity : "",
      message: item.message,
    });
  }
  return { valid: value.valid, issues };
}

function uuidArray(value: unknown): string[] | null {
  const values = stringArray(value);
  if (!values || values.some((item) => !UUID.test(item))) return null;
  return values;
}

function stringMatrix(value: unknown): string[][] | null {
  if (!Array.isArray(value)) return null;
  const rows: string[][] = [];
  for (const item of value) {
    const row = stringArray(item);
    if (!row) return null;
    rows.push(row);
  }
  return rows;
}

function stringArray(value: unknown): string[] | null {
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string")) return null;
  return value as string[];
}

function stringOf(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function stringOrNull(value: unknown): string | null | undefined {
  if (value === null) return null;
  if (typeof value === "string") return value;
  return undefined;
}

function numberOf(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
