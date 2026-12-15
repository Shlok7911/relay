import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { formatDatasetLabel } from "./dataset-labels";

describe("formatDatasetLabel", () => {
  it("maps known identifiers to product labels", () => {
    assert.equal(formatDatasetLabel("purchase_orders"), "Purchase Orders");
    assert.equal(formatDatasetLabel("vendor_master"), "Vendor Directory");
    assert.equal(formatDatasetLabel("employee_registry"), "Employee Directory");
    assert.equal(formatDatasetLabel("employee_directory"), "Employee Directory");
    assert.equal(formatDatasetLabel("expense_transactions"), "Expense Transactions");
  });

  it("humanizes unknown snake_case without inventing meaning", () => {
    assert.equal(formatDatasetLabel("custom_ledger_2024"), "Custom Ledger 2024");
  });

  it("preserves already readable names", () => {
    assert.equal(formatDatasetLabel("Northstar Finance"), "Northstar Finance");
  });
});
