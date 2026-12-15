import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { NAV_ITEMS, getNavItem, primaryNavLabels, titleForPath } from "./nav-items";

describe("primary navigation", () => {
  it("exposes the five everyday product destinations in order", () => {
    assert.deepEqual(primaryNavLabels(), [
      "Overview",
      "Assistant",
      "Knowledge",
      "Data Explorer",
      "Relationships",
    ]);
    assert.deepEqual(
      NAV_ITEMS.map((item) => item.href),
      ["/overview", "/assistant", "/knowledge", "/data", "/relationships"],
    );
  });

  it("keeps Imports out of the primary navigation", () => {
    assert.equal(
      NAV_ITEMS.some((item) => item.href === "/imports" || item.label === "Imports"),
      false,
    );
  });

  it("still resolves Knowledge and Data Explorer metadata", () => {
    assert.equal(getNavItem("/knowledge").label, "Knowledge");
    assert.equal(getNavItem("/data").label, "Data Explorer");
    assert.equal(getNavItem("/relationships").label, "Relationships");
  });

  it("keeps legacy Imports and Settings titles available without promoting them in nav", () => {
    assert.equal(titleForPath("/imports"), "Imports");
    assert.equal(titleForPath("/imports/new"), "Imports");
    assert.equal(titleForPath("/imports/abc/mapping"), "Imports");
    assert.equal(titleForPath("/settings"), "Settings");
    assert.equal(titleForPath("/relationships"), "Relationships");
    assert.equal(titleForPath("/data/dataset-1"), "Data Explorer");
    assert.equal(getNavItem("/imports").label, "Imports");
  });

  it("marks nested Knowledge and Data routes for header titles", () => {
    assert.equal(titleForPath("/knowledge/doc-1"), "Knowledge");
    assert.equal(titleForPath("/assistant"), "Assistant");
    assert.equal(titleForPath("/overview"), "Overview");
  });
});
