import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import { runInNewContext } from "node:vm";
import { fileURLToPath } from "node:url";

const source = readFileSync(fileURLToPath(new URL("./route.ts", import.meta.url)), "utf8");
const match = source.match(/function allowed\(method: string, parts: string\[\]\): boolean \{[\s\S]*?\n\}/);
if (match === null) {
  throw new Error("allowed() was not found in the relay proxy route");
}

const allowed = runInNewContext(
  `const JOB = "[0-9a-fA-F-]{36}";\n${match[0].replace(
    "function allowed(method: string, parts: string[]): boolean",
    "function allowed(method, parts)",
  )}\nallowed;`,
);

const job = "11111111-1111-4111-8111-111111111111";
const definition = "22222222-2222-4222-8222-222222222222";

describe("relay proxy relationship allowlist", () => {
  it("forwards relationship definition reads and writes, including detect and validate", () => {
    assert.equal(allowed("GET", ["imports", job, "relationship-definitions"]), true);
    assert.equal(allowed("POST", ["imports", job, "relationship-definitions"]), true);
    assert.equal(allowed("POST", ["imports", job, "relationship-definitions", "detect"]), true);
    assert.equal(allowed("POST", ["imports", job, "relationship-definitions", "validate"]), true);
    assert.equal(allowed("PATCH", ["imports", job, "relationship-definitions", definition]), true);
    assert.equal(allowed("DELETE", ["imports", job, "relationship-definitions", definition]), true);
    assert.equal(allowed("GET", ["imports", job, "relationships"]), true);
    assert.equal(allowed("POST", ["imports", job, "relationships"]), true);
  });

  it("forwards preview, issue, and commit reads and writes", () => {
    assert.equal(allowed("GET", ["imports", job, "preview"]), true);
    assert.equal(allowed("POST", ["imports", job, "preview"]), true);
    assert.equal(allowed("GET", ["imports", job, "issues"]), true);
    assert.equal(allowed("GET", ["imports", job, "commit"]), true);
    assert.equal(allowed("POST", ["imports", job, "commit"]), true);
  });

  it("keeps unknown and link paths unavailable", () => {
    assert.equal(allowed("PUT", ["imports", job, "preview"]), false);
    assert.equal(allowed("DELETE", ["imports", job, "commit"]), false);
    assert.equal(allowed("POST", ["imports", job, "issues"]), false);
    assert.equal(allowed("GET", ["imports", job, "relationships", "links"]), false);
    assert.equal(allowed("POST", ["imports", job, "relationship-definitions", definition]), false);
    assert.equal(allowed("GET", ["imports", job, "relationship-definitions", "detect"]), false);
    assert.equal(allowed("PATCH", ["imports", job, "relationship-definitions", "detect"]), false);
    assert.equal(allowed("GET", ["nope"]), false);
  });

  it("forwards knowledge documents and assistant questions, and keeps the workspace header server-side", () => {
    const documentId = "33333333-3333-4333-8333-333333333333";
    assert.equal(allowed("GET", ["documents"]), true);
    assert.equal(allowed("POST", ["documents"]), true);
    assert.equal(allowed("GET", ["documents", documentId]), true);
    assert.equal(allowed("DELETE", ["documents", documentId]), true);
    assert.equal(allowed("GET", ["documents", documentId, "chunks"]), true);
    assert.equal(allowed("POST", ["assistant", "questions"]), true);
    assert.equal(allowed("POST", ["assistant", "query"]), true);
    assert.equal(allowed("GET", ["assistant", "questions"]), false);
    assert.equal(allowed("GET", ["assistant", "query"]), false);
    assert.equal(allowed("PUT", ["assistant", "query"]), false);
    assert.equal(allowed("POST", ["documents", documentId]), false);
    assert.equal(allowed("GET", ["documents", documentId, "file"]), false);
    const datasetId = "44444444-4444-4444-8444-444444444444";
    const columnId = "55555555-5555-4555-8555-555555555555";
    assert.equal(allowed("GET", ["datasets"]), true);
    assert.equal(allowed("POST", ["datasets"]), true);
    assert.equal(allowed("GET", ["datasets", "catalog"]), true);
    assert.equal(allowed("POST", ["datasets", "query"]), true);
    assert.equal(allowed("GET", ["datasets", "query"]), false);
    assert.equal(allowed("POST", ["datasets", "catalog"]), false);
    assert.equal(allowed("GET", ["datasets", datasetId]), true);
    assert.equal(allowed("DELETE", ["datasets", datasetId]), true);
    assert.equal(allowed("POST", ["datasets", datasetId, "versions"]), true);
    assert.equal(allowed("GET", ["datasets", datasetId, "tables"]), true);
    assert.equal(allowed("GET", ["datasets", datasetId, "schema"]), true);
    assert.equal(allowed("GET", ["datasets", datasetId, "profile"]), true);
    assert.equal(allowed("GET", ["datasets", datasetId, "records"]), true);
    assert.equal(allowed("GET", ["datasets", datasetId, "issues"]), true);
    assert.equal(allowed("PATCH", ["datasets", datasetId, "columns", columnId]), true);
    assert.equal(allowed("GET", ["datasets", "fx-coverage"]), true);
    assert.equal(allowed("PUT", ["datasets", "fx-policy"]), true);
    assert.equal(allowed("POST", ["datasets", "fx-policy"]), false);
    assert.equal(allowed("GET", ["datasets", "reporting-currency"]), true);
    assert.equal(allowed("PUT", ["datasets", "reporting-currency"]), true);
    assert.equal(allowed("GET", ["datasets", datasetId, "currency-metadata"]), true);
    assert.equal(allowed("PUT", ["datasets", datasetId, "currency-metadata"]), true);
    assert.equal(allowed("POST", ["datasets", datasetId]), false);
    assert.equal(allowed("GET", ["datasets", datasetId, "file"]), false);
    assert.equal(allowed("PUT", ["datasets", datasetId, "columns", columnId]), false);
    const upstream = readFileSync(
      fileURLToPath(new URL("../../../../lib/api/upstream.ts", import.meta.url)),
      "utf8",
    );
    const relayConfig = readFileSync(fileURLToPath(new URL("../../../../lib/api/relay.ts", import.meta.url)), "utf8");
    assert.match(source, /relayServiceHeaders\(config\)/);
    assert.match(upstream, /headers\.set\("X-Workspace-Id", config\.workspaceId\)/);
    assert.match(upstream, /X-Relay-Service-Token/);
    assert.match(relayConfig, /RELAY_SERVICE_SECRET/);
    assert.doesNotMatch(relayConfig, /NEXT_PUBLIC_RELAY_SERVICE_SECRET/);
    assert.doesNotMatch(source, /request\.headers\.get\("x-workspace-id"\)/i);
    assert.doesNotMatch(source, /request\.headers\.get\("authorization"\)/i);
    assert.doesNotMatch(source, /request\.headers\.get\("x-relay-service-token"\)/i);
  });

  it("returns not_found before contacting the workspace service", () => {
    const guard = source.indexOf("if (!allowed(request.method, parts))");
    const missing = source.indexOf('return jsonError(404, "not_found"');
    const connect = source.indexOf("await connection()");
    assert.ok(guard !== -1 && missing !== -1 && connect !== -1);
    assert.ok(guard < missing && missing < connect);
    assert.match(source, /export async function PATCH/);
    assert.match(source, /export async function DELETE/);
    assert.match(source, /relayServiceHeaders\(config\)/);
  });
});
