import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { relayServiceHeaders } from "./upstream";

const workspaceId = "11111111-1111-4111-8111-111111111111";

describe("relayServiceHeaders", () => {
  it("attaches the server workspace and service secret", () => {
    const headers = relayServiceHeaders({ workspaceId, serviceToken: "server-secret" });
    assert.equal(headers.get("X-Workspace-Id"), workspaceId);
    assert.equal(headers.get("X-Relay-Service-Token"), "server-secret");
    assert.equal(headers.get("Accept"), "application/json");
  });

  it("ignores browser workspace, authorization, and service-token headers", () => {
    const headers = relayServiceHeaders(
      { workspaceId, serviceToken: "server-secret" },
      {
        "X-Workspace-Id": "22222222-2222-4222-8222-222222222222",
        Authorization: "Bearer browser-token",
        Cookie: "session=browser",
        "X-Relay-Service-Token": "browser-secret",
        "Content-Type": "application/json",
      },
    );
    assert.equal(headers.get("X-Workspace-Id"), workspaceId);
    assert.equal(headers.get("X-Relay-Service-Token"), "server-secret");
    assert.equal(headers.get("Authorization"), null);
    assert.equal(headers.get("Cookie"), null);
    assert.equal(headers.get("Content-Type"), "application/json");
  });

  it("omits the service header when the server has no secret", () => {
    const headers = relayServiceHeaders({ workspaceId, serviceToken: "" });
    assert.equal(headers.get("X-Relay-Service-Token"), null);
    assert.equal(headers.get("X-Workspace-Id"), workspaceId);
  });
});
