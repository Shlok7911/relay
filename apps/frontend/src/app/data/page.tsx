import type { Metadata } from "next";
import { DatasetLibrary } from "@/components/data/dataset-library";
import { RelationshipBoard } from "@/components/data/relationship-board";
import { overviewPageClass } from "@/components/overview/overview-layout";
import { getNavItem } from "@/components/shell/nav-items";
import { loadDatasets, loadRelationshipBoard } from "@/lib/data/load";

const page = getNavItem("/data");

export const instant = false;

export const metadata: Metadata = {
  title: page.label,
  description: page.description,
};

export default async function DataPage() {
  const [loaded, relationships] = await Promise.all([loadDatasets(), loadRelationshipBoard()]);
  return (
    <div className={overviewPageClass}>
      <header className="flex max-w-2xl flex-col gap-2">
        <h1 className="text-h1 text-foreground">Data Explorer</h1>
        <p className="text-body-lg text-muted-foreground">{page.description}</p>
      </header>
      <RelationshipBoard
        initialRelationships={relationships.relationships}
        initialGraph={relationships.graph}
        initialError={relationships.error}
      />
      <DatasetLibrary initialDatasets={loaded.datasets} initialError={loaded.error} />
    </div>
  );
}
