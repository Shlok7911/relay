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
    assert.equal(allowed("GET", ["assistant", "questions"]), false);
    assert.equal(allowed("POST", ["documents", documentId]), false);
    assert.equal(allowed("GET", ["documents", documentId, "file"]), false);
    assert.match(source, /headers\.set\("X-Workspace-Id", config\.workspaceId\)/);
    assert.doesNotMatch(source, /request\.headers\.get\("x-workspace-id"\)/i);
  });

  it("returns not_found before contacting the workspace service", () => {
    const guard = source.indexOf("if (!allowed(request.method, parts))");
    const missing = source.indexOf('return jsonError(404, "not_found"');
    const connect = source.indexOf("await connection()");
    assert.ok(guard !== -1 && missing !== -1 && connect !== -1);
    assert.ok(guard < missing && missing < connect);
    assert.match(source, /export async function PATCH/);
    assert.match(source, /export async function DELETE/);
    assert.match(source, /X-Workspace-Id/);
  });
});
