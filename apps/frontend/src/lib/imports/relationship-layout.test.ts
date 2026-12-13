import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { layoutRelationships, type RankedDefinition } from "@/lib/imports/relationship-layout";

function direct(overrides: Partial<RankedDefinition>): RankedDefinition {
  return {
    role: "direct",
    source_entity: "hr_request",
    target_entity: "employee",
    cardinality: "many_to_one",
    fk_entity: "hr_request",
    referenced_entity: "employee",
    junction_entity: null,
    ...overrides,
  };
}

describe("relationship layout", () => {
  it("returns the same coordinates for the same input", () => {
    const input = {
      entities: ["employee", "hr_request", "department"],
      entityOrder: ["department", "employee", "hr_request"],
      definitions: [
        direct({}),
        direct({
          source_entity: "employee",
          target_entity: "department",
          fk_entity: "employee",
          referenced_entity: "department",
        }),
      ],
    };
    assert.deepEqual(layoutRelationships(input), layoutRelationships(input));
  });

  it("places the referenced entity before the foreign-key entity", () => {
    const nodes = layoutRelationships({
      entities: ["hr_request", "employee"],
      entityOrder: ["employee", "hr_request"],
      definitions: [direct({})],
    });
    const employee = nodes.find((node) => node.entity === "employee");
    const request = nodes.find((node) => node.entity === "hr_request");
    assert.ok(employee);
    assert.ok(request);
    assert.equal(employee.rank, 0);
    assert.equal(request.rank, 1);
    assert.equal(employee.x, 48);
    assert.equal(request.x, 328);
    assert.ok(employee.x < request.x);
  });

  it("does not let a self-loop create a rank cycle", () => {
    const nodes = layoutRelationships({
      entities: ["department", "employee"],
      entityOrder: ["department", "employee"],
      definitions: [
        direct({
          source_entity: "employee",
          target_entity: "department",
          fk_entity: "employee",
          referenced_entity: "department",
        }),
        direct({
          source_entity: "employee",
          target_entity: "employee",
          fk_entity: "employee",
          referenced_entity: "employee",
        }),
      ],
    });
    const department = nodes.find((node) => node.entity === "department");
    const employee = nodes.find((node) => node.entity === "employee");
    assert.ok(department);
    assert.ok(employee);
    assert.equal(department.rank, 0);
    assert.equal(employee.rank, 1);
    assert.equal(department.x, 48);
    assert.equal(employee.x, 328);
  });

  it("keeps a cycle in one rank", () => {
    const nodes = layoutRelationships({
      entities: ["alpha", "beta"],
      entityOrder: ["beta", "alpha"],
      definitions: [
        direct({
          source_entity: "alpha",
          target_entity: "beta",
          fk_entity: "alpha",
          referenced_entity: "beta",
        }),
        direct({
          source_entity: "beta",
          target_entity: "alpha",
          fk_entity: "beta",
          referenced_entity: "alpha",
        }),
      ],
    });
    assert.equal(nodes.length, 2);
    assert.equal(nodes[0]?.entity, "beta");
    assert.equal(nodes[1]?.entity, "alpha");
    assert.equal(nodes[0]?.rank, 0);
    assert.equal(nodes[1]?.rank, 0);
    assert.equal(nodes[0]?.x, 48);
    assert.equal(nodes[1]?.x, 48);
    assert.equal(nodes[0]?.y, 48);
    assert.equal(nodes[1]?.y, 188);
  });

  it("breaks ties with the backend entity order", () => {
    const nodes = layoutRelationships({
      entities: ["employee", "hr_request"],
      entityOrder: ["hr_request", "employee"],
      definitions: [],
    });
    assert.deepEqual(
      nodes.map((node) => [node.entity, node.x, node.y]),
      [
        ["hr_request", 48, 48],
        ["employee", 48, 188],
      ],
    );
  });

  it("places both referenced entities before a many-to-many junction", () => {
    const nodes = layoutRelationships({
      entities: ["approval", "employee", "expense_claim"],
      entityOrder: ["employee", "expense_claim", "approval"],
      definitions: [
        {
          role: "many_to_many",
          source_entity: "expense_claim",
          target_entity: "employee",
          cardinality: "many_to_many",
          fk_entity: null,
          referenced_entity: null,
          junction_entity: "approval",
        },
      ],
    });
    const approval = nodes.find((node) => node.entity === "approval");
    const employee = nodes.find((node) => node.entity === "employee");
    const claim = nodes.find((node) => node.entity === "expense_claim");
    assert.ok(approval && employee && claim);
    assert.equal(employee.rank, 0);
    assert.equal(claim.rank, 0);
    assert.equal(approval.rank, 1);
    assert.equal(employee.y, 48);
    assert.equal(claim.y, 188);
  });
});
