import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { AppRouterContext, type AppRouterInstance } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { EntityPanel } from "@/components/imports/entity-panel";
import { RelationshipEdgeChip, RelationshipMultiplicityMark } from "@/components/imports/relationship-edge-chip";
import { RelationshipEntityCard } from "@/components/imports/relationship-entity-node";
import { RelationshipToolbar } from "@/components/imports/relationship-toolbar";
import { entityLabel } from "@/lib/imports/format";
import {
  canvasEntities,
  relationshipEdgeModels,
  type ClassifiedSheet,
  type RelationshipDefinition,
  type RelationshipDefinitionList,
  type RelationshipEdgeModel,
  type RelationshipSummary,
} from "@/lib/imports/relationships";

const JOB_ID = "11111111-1111-4111-8111-111111111111";
const PROFILE_ID = "22222222-2222-4222-8222-222222222222";

const router: AppRouterInstance = {
  back() {},
  forward() {},
  refresh() {},
  push() {},
  replace() {},
  prefetch() {},
  bfcacheId: "test",
};

function definition(id: string, overrides: Partial<RelationshipDefinition> = {}): RelationshipDefinition {
  return {
    id,
    role: "direct",
    source_entity: "hr_request",
    source_field: "employee_id",
    target_entity: "employee",
    target_field: "employee_id",
    cardinality: "many_to_one",
    fk_entity: "hr_request",
    fk_field: "employee_id",
    referenced_entity: "employee",
    referenced_field: "employee_id",
    dangling: "error",
    status: "trusted",
    origin: "registry",
    review_required: false,
    user_modified: false,
    confirmed_by: "system",
    junction_entity: null,
    parent_definition_id: null,
    leg_definition_ids: [],
    evidence: { registry_match: true },
    validation: { valid: true, issues: [] },
    ...overrides,
  };
}

function list(detected: boolean, definitions: RelationshipDefinition[], entityOrder: string[]): RelationshipDefinitionList {
  return {
    job_id: JOB_ID,
    mapping_revision: 3,
    schema_version: "1.0.0",
    entity_order: entityOrder,
    detected,
    definitions,
  };
}

const classified: ClassifiedSheet[] = [
  { name: "Scratchpad", classified_entity: null },
  { name: "People", classified_entity: "employee" },
  { name: "Staff", classified_entity: "employee" },
  { name: "Requests", classified_entity: "hr_request" },
];

function renderEdge(model: RelationshipEdgeModel, selected = false): string {
  return renderToStaticMarkup(
    <>
      <RelationshipMultiplicityMark mark={model.sourceMark} end="source" />
      <RelationshipMultiplicityMark mark={model.targetMark} end="target" />
      <RelationshipEdgeChip model={model} selected={selected} />
    </>,
  );
}

function renderToolbar(overrides: Partial<Parameters<typeof RelationshipToolbar>[0]> = {}) {
  const definitions = list(true, [definition("33333333-3333-4333-8333-333333333333")], ["employee", "hr_request"]);
  return renderToStaticMarkup(
    <RelationshipToolbar
      mode="confirmed"
      definitions={definitions}
      busy={false}
      error={null}
      summary={null}
      showRejected={false}
      onShowRejected={() => {}}
      onDetect={() => {}}
      onValidate={() => {}}
      onResolve={() => {}}
      {...overrides}
    />,
  );
}

describe("relationship canvas entities", () => {
  it("does not turn an unassigned sheet into a node", () => {
    const entities = canvasEntities(classified);
    const html = entities
      .map((entity) =>
        renderToStaticMarkup(
          <RelationshipEntityCard label={entityLabel(entity.key)} entityKey={entity.key} selected={false} />,
        ),
      )
      .join("");
    assert.equal(html.includes("Scratchpad"), false);
    assert.equal(entities.some((entity) => entity.sheets.includes("Scratchpad")), false);
    assert.equal(entities.some((entity) => entity.key === "employee"), true);
  });

  it("uses one node when several sheets share an entity", () => {
    const entities = canvasEntities(classified);
    const employee = entities.filter((entity) => entity.key === "employee");
    assert.equal(employee.length, 1);
    assert.deepEqual(employee[0]?.sheets, ["People", "Staff"]);
    const html = renderToStaticMarkup(
      <AppRouterContext.Provider value={router}>
        <EntityPanel jobId={JOB_ID} entityKey="employee" sheetNames={employee[0]?.sheets ?? []} />
      </AppRouterContext.Provider>,
    );
    assert.match(html, new RegExp(`/imports/${JOB_ID}/mapping\\?sheet=People`));
    assert.match(html, new RegExp(`/imports/${JOB_ID}/mapping\\?sheet=Staff`));
    assert.equal(html.includes("Scratchpad"), false);
  });

  it("links a sheet name that needs encoding", () => {
    const html = renderToStaticMarkup(
      <AppRouterContext.Provider value={router}>
        <EntityPanel jobId={JOB_ID} entityKey="hr_request" sheetNames={["HR Requests"]} />
      </AppRouterContext.Provider>,
    );
    assert.match(html, /sheet=HR%20Requests/);
    assert.match(html, /HR Requests/);
  });
});

describe("relationship edge labels", () => {
  const hr = definition("33333333-3333-4333-8333-333333333333");
  const edges = relationshipEdgeModels(list(true, [hr], ["employee", "hr_request"]), classified, false);
  const model = edges.find((edge) => edge.source === "hr_request" && edge.target === "employee");

  it("renders N:1, both multiplicity marks, and the field label for hr_request to employee", () => {
    assert.ok(model);
    const html = renderEdge(model);
    assert.match(html, /N:1/);
    assert.match(html, /employee_id → employee_id/);
    assert.match(html, /data-relationship-mark="source"[^>]*>N</);
    assert.match(html, /data-relationship-mark="target"[^>]*>1</);
  });

  it("labels a trusted relationship From registry", () => {
    assert.ok(model);
    const html = renderEdge(model);
    assert.match(html, /From registry/);
    assert.equal(html.includes("Approved"), false);
  });

  it("labels suggested and approved relationships", () => {
    const suggested = relationshipEdgeModels(
      list(true, [definition("33333333-3333-4333-8333-333333333333", { status: "suggested", confirmed_by: null })], ["employee", "hr_request"]),
      classified,
      false,
    )[0];
    const approved = relationshipEdgeModels(
      list(
        true,
        [definition("44444444-4444-4444-8444-444444444444", { status: "approved", confirmed_by: "user", user_modified: true })],
        ["employee", "hr_request"],
      ),
      classified,
      false,
    )[0];
    assert.ok(suggested && approved);
    assert.match(renderEdge(suggested), /Needs review/);
    const approvedHtml = renderEdge(approved);
    assert.match(approvedHtml, /Approved by you/);
    assert.match(approvedHtml, /Edited/);
  });

  it("hides rejected relationships until requested", () => {
    const rejected = definition("55555555-5555-4555-8555-555555555555", {
      source_entity: "employee",
      target_entity: "employee",
      source_field: "manager_id",
      fk_entity: "employee",
      referenced_entity: "employee",
      status: "rejected",
      confirmed_by: "user",
    });
    const hidden = relationshipEdgeModels(list(true, [hr, rejected], ["employee", "hr_request"]), classified, false);
    const shown = relationshipEdgeModels(list(true, [hr, rejected], ["employee", "hr_request"]), classified, true);
    assert.equal(hidden.some((edge) => edge.id === rejected.id), false);
    assert.equal(shown.some((edge) => edge.id === rejected.id), true);
    const html = hidden.map((edge) => renderEdge(edge)).join("");
    assert.equal(html.includes("manager_id"), false);
    assert.match(renderEdge(shown.find((edge) => edge.id === rejected.id) as RelationshipEdgeModel), /Rejected/);
  });

  it("renders an N:M parent and its adopted legs", () => {
    const parentId = "66666666-6666-4666-8666-666666666666";
    const claimLeg = "77777777-7777-4777-8777-777777777777";
    const employeeLeg = "88888888-8888-4888-8888-888888888888";
    const sheets: ClassifiedSheet[] = [
      { name: "Claims", classified_entity: "expense_claim" },
      { name: "People", classified_entity: "employee" },
      { name: "Approvals", classified_entity: "approval" },
    ];
    const parent = definition(parentId, {
      role: "many_to_many",
      source_entity: "expense_claim",
      source_field: "expense_claim_id",
      target_entity: "employee",
      target_field: "employee_id",
      cardinality: "many_to_many",
      fk_entity: null,
      fk_field: null,
      referenced_entity: null,
      referenced_field: null,
      junction_entity: "approval",
      leg_definition_ids: [claimLeg, employeeLeg],
      status: "suggested",
      confirmed_by: null,
      review_required: true,
    });
    const legs = [
      definition(claimLeg, {
        role: "junction_fk",
        source_entity: "approval",
        source_field: "expense_claim_id",
        target_entity: "expense_claim",
        target_field: "expense_claim_id",
        cardinality: "many_to_one",
        fk_entity: "approval",
        fk_field: "expense_claim_id",
        referenced_entity: "expense_claim",
        referenced_field: "expense_claim_id",
        parent_definition_id: parentId,
        status: "approved",
        confirmed_by: "user",
      }),
      definition(employeeLeg, {
        role: "junction_fk",
        source_entity: "approval",
        source_field: "employee_id",
        target_entity: "employee",
        target_field: "employee_id",
        cardinality: "many_to_one",
        fk_entity: "approval",
        fk_field: "employee_id",
        referenced_entity: "employee",
        referenced_field: "employee_id",
        parent_definition_id: parentId,
      }),
    ];
    const models = relationshipEdgeModels(list(true, [parent, ...legs], ["employee", "expense_claim", "approval"]), sheets, false);
    const parentEdge = models.find((edge) => edge.id === parentId);
    const adopted = models.filter((edge) => edge.includedInManyToMany);
    assert.ok(parentEdge);
    assert.equal(adopted.length, 2);
    const parentHtml = renderEdge(parentEdge);
    assert.match(parentHtml, /N:M/);
    assert.match(parentHtml, /expense_claim_id → employee_id/);
    assert.match(parentHtml, /via approval/);
    assert.match(parentHtml, /data-relationship-mark="source"[^>]*>N</);
    assert.match(parentHtml, /data-relationship-mark="target"[^>]*>M</);
    for (const leg of adopted) {
      const html = renderEdge(leg);
      assert.match(html, /N:1/);
      assert.match(html, /Included in N:M/);
      assert.match(html, /Needs review/);
      assert.equal(html.includes("Approved by you"), false);
      assert.match(html, /data-relationship-mark="source"[^>]*>N</);
      assert.match(html, /data-relationship-mark="target"[^>]*>1</);
      assert.equal(leg.selectsId, parentId);
      assert.equal(leg.dashed, true);
    }
  });
});

describe("relationship actions", () => {
  it("does not invent edges before detection", () => {
    const planted = definition("33333333-3333-4333-8333-333333333333");
    const definitions = list(false, [planted], ["employee", "hr_request"]);
    const edges = relationshipEdgeModels(definitions, classified, false);
    assert.equal(edges.length, 0);
    const html = renderToolbar({ definitions });
    assert.match(html, /Relationships have not been generated for this mapping revision/);
    assert.match(html, /Generate relationships/);
    assert.equal(html.includes("Validate"), false);
    assert.equal(html.includes(">Resolve<"), false);
    assert.equal(html.includes("employee_id"), false);
    assert.equal(html.includes("From registry"), false);
  });

  it("gives a locked job no write actions", () => {
    const html = renderToolbar({
      mode: "locked",
      definitions: list(
        true,
        [definition("33333333-3333-4333-8333-333333333333", { status: "rejected", confirmed_by: "user" })],
        ["employee", "hr_request"],
      ),
    });
    assert.equal(html.includes("<button"), false);
    assert.equal(html.includes("<input"), false);
    assert.equal(html.includes("Generate relationships"), false);
    assert.equal(html.includes("Update suggestions"), false);
    assert.equal(html.includes("Validate"), false);
    assert.equal(html.includes("Resolve"), false);
    assert.equal(html.includes("Show rejected"), false);
    assert.match(html, /Rejected relationships are hidden/);
    assert.match(html, /Trusted/);
    assert.match(html, /Mapping revision/);
  });

  it("renders the summary counts returned by resolve", () => {
    const summary: RelationshipSummary = {
      job_id: JOB_ID,
      mapping_revision: 3,
      mapping_profile_id: PROFILE_ID,
      schema_version: "1.0.0",
      scope: "full",
      resolved_count: 7,
      missing_count: 1,
      ambiguous_count: 2,
      empty_count: 4,
      target_absent_count: 5,
      blocking_issue_count: 6,
      warning_count: 8,
      ready_for_import: false,
      dependency_order: ["employee", "hr_request"],
      self_references: ["employee.manager_id"],
      entity_cycles: [["alpha", "beta"]],
      blocked_entities: ["expense_claim"],
    };
    const html = renderToolbar({ summary });
    assert.match(html, /Resolution summary/);
    assert.match(html, />7</);
    assert.match(html, />1</);
    assert.match(html, /employee\.manager_id/);
    assert.match(html, /alpha → beta/);
    assert.match(html, /expense_claim/);
    assert.match(html, />No</);
  });
});
