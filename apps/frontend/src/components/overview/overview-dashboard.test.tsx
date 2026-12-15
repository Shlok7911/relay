import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { OverviewDashboard } from "@/components/overview/overview-dashboard";
import { OverviewHeader } from "@/components/overview/overview-header";
import { QuickActions } from "@/components/overview/quick-actions";
import { OVERVIEW_TAGLINE } from "@/lib/overview/build-snapshot";
import type { OverviewSnapshot } from "@/lib/overview/types";

function baseSnapshot(overrides: Partial<OverviewSnapshot> = {}): OverviewSnapshot {
  return {
    workspace: {
      name: "Northstar Systems Group",
      id: "6b01b8ce-4ed0-4831-8199-881be1f1093a",
      slug: "northstar-systems-group",
    },
    tagline: OVERVIEW_TAGLINE,
    workforce: {
      status: "not_configured",
      detail: "No authoritative headcount source is configured.",
    },
    financial: {
      status: "multi_currency",
      currencies: ["CAD", "EUR", "GBP", "QAR", "SGD", "USD"],
      period: "2025",
      detail: "Currencies are not combined.",
    },
    businessData: {
      status: "ready",
      value: 17,
      display: "17",
      detail: "2,519 records across current dataset versions.",
    },
    knowledge: {
      status: "ready",
      value: 72,
      display: "72",
      detail: "Indexed and available to the Assistant.",
    },
    insights: [
      {
        status: "ready",
        id: "expenditure-by-quarter-2025",
        title: "Expenditure by quarter",
        description: "Transaction expenditure from expense transactions.",
        period: "2025",
        currencyNote: "Original currencies only.",
        rows: [{ id: "2025-Q1", label: "2025-Q1", value: "USD 96,460.09 · QAR 684,368.31" }],
      },
    ],
    knowledgeSnapshot: {
      status: "ready",
      indexedCount: 72,
      totalCount: 72,
      processingCount: 0,
      failedCount: 0,
      types: [{ label: "Markdown", count: 72 }],
      recent: [
        {
          id: "11111111-1111-4111-8111-111111111111",
          filename: "company_overview.md",
          status: "ready",
          createdAt: "2026-12-13T20:27:57.783280Z",
        },
      ],
    },
    connectedData: {
      status: "ready",
      datasetCount: 2,
      recordCount: 160,
      relationshipCount: 68,
      datasets: [
        {
          id: "11111111-1111-4111-8111-111111111111",
          name: "expense_transactions",
          label: "Expense Transactions",
          status: "ready",
          rowCount: 1200,
          uploadedAt: "2026-12-13T21:53:38.810113Z",
        },
        {
          id: "22222222-2222-4222-8222-222222222222",
          name: "purchase_orders",
          label: "Purchase Orders",
          status: "ready",
          rowCount: 120,
          uploadedAt: null,
        },
      ],
    },
    ...overrides,
  };
}

describe("Overview dashboard presentation", () => {
  it("identifies the company from workspace metadata", () => {
    const html = renderToStaticMarkup(
      <OverviewHeader
        workspaceName="Northstar Systems Group"
        tagline={OVERVIEW_TAGLINE}
        slug="northstar-systems-group"
      />,
    );
    assert.match(html, /Northstar Systems Group/);
    assert.match(html, /northstar-systems-group/);
    assert.match(html, /Ask Assistant/);
    assert.match(html, /href="\/assistant"/);
    assert.equal(html.includes("/imports"), false);
  });

  it("renders KPI values and honest unconfigured headcount", () => {
    const html = renderToStaticMarkup(<OverviewDashboard data={baseSnapshot()} />);
    assert.match(html, /Not configured/);
    assert.match(html, /6 currencies/);
    assert.match(html, />17</);
    assert.match(html, />72</);
    assert.match(html, /Expense Transactions/);
    assert.match(html, /Purchase Orders/);
    assert.equal(html.includes("Import jobs"), false);
  });

  it("routes CTAs to the current product surfaces", () => {
    const html = renderToStaticMarkup(<QuickActions />);
    assert.match(html, /href="\/assistant"/);
    assert.match(html, /href="\/knowledge"/);
    assert.match(html, /href="\/data"/);
    assert.match(html, /href="\/relationships"/);
    assert.equal(html.includes("/imports"), false);
  });

  it("shows unavailable states without inventing zeros", () => {
    const html = renderToStaticMarkup(
      <OverviewDashboard
        data={baseSnapshot({
          financial: { status: "unavailable", detail: "Financial expenditure totals could not be loaded." },
          knowledgeSnapshot: {
            status: "unavailable",
            title: "Knowledge unavailable",
            description: "Indexed documents could not be loaded.",
          },
          connectedData: {
            status: "unavailable",
            title: "Connected data unavailable",
            description: "Datasets could not be listed for this workspace.",
          },
          insights: [
            {
              status: "unavailable",
              title: "Expenditure by quarter",
              description: "Quarterly expenditure could not be loaded.",
            },
          ],
        })}
      />,
    );
    assert.match(html, /Financial expenditure totals could not be loaded/);
    assert.match(html, /Knowledge unavailable/);
    assert.match(html, /Connected data unavailable/);
    assert.equal(html.includes("Import jobs"), false);
  });
});
