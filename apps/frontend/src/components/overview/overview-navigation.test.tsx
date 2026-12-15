import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { OverviewHeader } from "@/components/overview/overview-header";
import { QuickActions } from "@/components/overview/quick-actions";
import { RecentImports } from "@/components/overview/recent-imports";
import { OVERVIEW_TAGLINE } from "@/lib/overview/build-snapshot";

describe("Overview imports visibility", () => {
  it("routes the primary CTA to Assistant instead of Imports", () => {
    const html = renderToStaticMarkup(
      <OverviewHeader workspaceName="Northstar Systems Group" tagline={OVERVIEW_TAGLINE} />,
    );
    assert.match(html, /href="\/assistant"/);
    assert.match(html, /Ask Assistant/);
    assert.equal(html.includes("/imports"), false);
  });

  it("keeps quick actions inside the everyday product surfaces", () => {
    const html = renderToStaticMarkup(<QuickActions />);
    assert.match(html, /href="\/assistant"/);
    assert.match(html, /href="\/knowledge"/);
    assert.match(html, /href="\/data"/);
    assert.match(html, /href="\/relationships"/);
    assert.equal(html.includes("/imports"), false);
    assert.equal(html.includes("New import"), false);
    assert.equal(html.includes("Import jobs"), false);
  });

  it("does not promote a View all imports shortcut", () => {
    const html = renderToStaticMarkup(
      <RecentImports
        state={{
          status: "empty",
          title: "No uploads to show",
          description: "Recent files will appear here when uploads can be listed.",
        }}
      />,
    );
    assert.equal(html.includes("/imports"), false);
    assert.equal(html.includes("View all imports"), false);
  });
});
