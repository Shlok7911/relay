import type { Metadata } from "next";
import { RelationshipBoard } from "@/components/data/relationship-board";
import { overviewPageClass } from "@/components/overview/overview-layout";
import { getNavItem } from "@/components/shell/nav-items";
import { loadRelationshipBoard } from "@/lib/data/load";

const page = getNavItem("/relationships");

export const instant = false;

export const metadata: Metadata = {
  title: page.label,
  description: page.description,
};

export default async function RelationshipsPage() {
  const relationships = await loadRelationshipBoard();
  return (
    <div className={overviewPageClass}>
      <header className="flex max-w-2xl flex-col gap-2">
        <h1 id="relationships-heading" className="text-h1 text-foreground">
          Relationships
        </h1>
        <p className="text-body-lg text-muted-foreground">
          How is information across our company datasets connected?
        </p>
      </header>
      <RelationshipBoard
        initialRelationships={relationships.relationships}
        initialGraph={relationships.graph}
        initialError={relationships.error}
      />
    </div>
  );
}
