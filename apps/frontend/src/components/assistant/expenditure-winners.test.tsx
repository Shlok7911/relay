import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { ExpenditureWinnerCards, expenditureWinnerGroups } from "@/components/assistant/expenditure-winners";
import { ACTIVE_WORKSPACE_NAME } from "@/lib/workspace";

const columns = [
  { key: "source", label: "Source", data_type: "string", semantic_role: null, is_aggregation: false },
  { key: "metric", label: "Metric", data_type: "string", semantic_role: null, is_aggregation: false },
  { key: "currency", label: "Currency", data_type: "string", semantic_role: null, is_aggregation: false },
  { key: "period", label: "Period", data_type: "string", semantic_role: null, is_aggregation: false },
  { key: "amount", label: "Amount", data_type: "decimal", semantic_role: null, is_aggregation: true },
  { key: "version", label: "Version", data_type: "string", semantic_role: null, is_aggregation: false },
  { key: "tie", label: "Tie", data_type: "string", semantic_role: null, is_aggregation: false },
];

describe("expenditure winner cards", () => {
  it("groups a currency tie and keeps a second currency separate", () => {
    const groups = expenditureWinnerGroups(columns, [
      {
        source: "expense_transactions",
        metric: "actual expenditure",
        currency: "QAR",
        period: "2025-Q1",
        amount: "10.00",
        version: "version 3",
        tie: "yes",
      },
      {
        source: "expense_transactions",
        metric: "actual expenditure",
        currency: "QAR",
        period: "2025-Q2",
        amount: "10.00",
        version: "version 3",
        tie: "yes",
      },
      {
        source: "expense_transactions",
        metric: "actual expenditure",
        currency: "USD",
        period: "2025-Q1",
        amount: "99.00",
        version: "version 3",
        tie: "no",
      },
    ]);
    assert.ok(groups);
    assert.equal(groups.length, 2);
    assert.deepEqual(groups[0].periods, ["2025-Q1", "2025-Q2"]);
    assert.equal(groups[0].tied, true);
    assert.equal(groups[1].currency, "USD");
    assert.equal(groups[1].tied, false);
    const html = renderToStaticMarkup(<ExpenditureWinnerCards groups={groups} />);
    assert.match(html, /QAR/);
    assert.match(html, /USD/);
    assert.match(html, /Tied quarters/);
    assert.match(html, /actual expenditure/);
    assert.match(html, /version 3/);
  });

  it("uses Northstar Systems Group as the shell workspace name", () => {
    assert.equal(ACTIVE_WORKSPACE_NAME, "Northstar Systems Group");
    assert.equal(ACTIVE_WORKSPACE_NAME.toLowerCase().includes("nexora"), false);
  });

  it("has no Nexora branding in active frontend source", () => {
    const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
    const hits: string[] = [];
    walk(root, hits);
    assert.deepEqual(hits, []);
  });
});

function walk(directory: string, hits: string[]) {
  for (const entry of readdirSync(directory)) {
    const full = path.join(directory, entry);
    if (statSync(full).isDirectory()) {
      if (entry === "node_modules" || entry === ".next") continue;
      walk(full, hits);
      continue;
    }
    if (!/\.(ts|tsx|css|md)$/.test(entry) || entry.endsWith(".test.tsx") || entry.endsWith(".test.ts")) continue;
    const text = readFileSync(full, "utf8");
    if (/nexora/i.test(text)) hits.push(full);
  }
}
