"use client";

import dynamic from "next/dynamic";
import { useId, useState } from "react";
import { ChevronDown, LayoutList, Waypoints } from "lucide-react";
import { RelationshipCard } from "@/components/data/relationship-card";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import { readRelayFailure } from "@/lib/api/errors";
import { cn } from "@/lib/cn";
import {
  matchesAudienceFilter,
  parseRelationshipGraph,
  parseRelationshipList,
  type GovernedRelationship,
  type RelationshipAudienceFilter,
  type RelationshipGraph,
} from "@/lib/data/relationships";

const RelationshipConnectionMap = dynamic(
  () =>
    import("@/components/data/relationship-connection-map").then((module) => module.RelationshipConnectionMap),
  {
    ssr: false,
    loading: () => (
      <p className="rounded-xl border border-dashed border-border-strong bg-surface-sunken px-4 py-8 text-body text-muted-foreground">
        Loading connection map…
      </p>
    ),
  },
);

const FILTERS: Array<{ id: RelationshipAudienceFilter; label: string }> = [
  { id: "all", label: "All connections" },
  { id: "usable", label: "Usable" },
  { id: "needs_attention", label: "Needs attention" },
  { id: "not_usable", label: "Not usable" },
];

type RelationshipViewMode = "cards" | "map";

export function RelationshipBoard({
  initialRelationships,
  initialGraph,
  initialError,
}: {
  initialRelationships: GovernedRelationship[];
  initialGraph: RelationshipGraph | null;
  initialError: string | null;
}) {
  const [rows, setRows] = useState(initialRelationships);
  const [graph, setGraph] = useState(initialGraph);
  const [error, setError] = useState(initialError);
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState<RelationshipAudienceFilter>("all");
  const [view, setView] = useState<RelationshipViewMode>("cards");
  const [selected, setSelected] = useState<string | null>(null);
  const [governanceOpen, setGovernanceOpen] = useState(false);
  const governanceId = useId();

  async function load() {
    const [listResponse, graphResponse] = await Promise.all([
      fetch("/api/relay/relationships", { cache: "no-store" }),
      fetch("/api/relay/relationships/graph", { cache: "no-store" }),
    ]);
    if (!listResponse.ok) {
      setError((await readRelayFailure(listResponse)).message);
      return;
    }
    const list = parseRelationshipList(await listResponse.json());
    const drawn = graphResponse.ok ? parseRelationshipGraph(await graphResponse.json()) : null;
    if (!list) {
      setError("The relationship catalog could not be read.");
      return;
    }
    setRows(list);
    setGraph(drawn);
    setError(null);
  }

  async function run(path: string) {
    setBusy(true);
    setError(null);
    try {
      const response = await fetch(path, { method: "POST" });
      if (!response.ok) {
        setError((await readRelayFailure(response)).message);
        return;
      }
      await load();
    } catch {
      setError("The workspace service could not be reached.");
    } finally {
      setBusy(false);
    }
  }

  const visible = rows.filter((row) => matchesAudienceFilter(row, filter));
  const usableCount = rows.filter((row) => row.safe_for_execution).length;

  return (
    <section className="flex flex-col gap-6" aria-labelledby="relationships-heading">
      <div className="flex flex-col gap-2">
        <p className="text-body text-muted-foreground">
          {rows.length === 0
            ? "No dataset connections are available yet."
            : `${usableCount} of ${rows.length} connection${rows.length === 1 ? "" : "s"} approved and usable for answers.`}
        </p>
      </div>

      {error ? (
        <p role="alert" className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
          {error}
        </p>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2" role="group" aria-label="Filter connections">
          {FILTERS.map((item) => (
            <button
              key={item.id}
              type="button"
              className={cn(filter === item.id ? primaryActionClass : secondaryActionClass)}
              aria-pressed={filter === item.id}
              onClick={() => setFilter(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap gap-2" role="group" aria-label="Relationship view">
          <button
            type="button"
            className={cn(view === "cards" ? primaryActionClass : secondaryActionClass)}
            aria-pressed={view === "cards"}
            onClick={() => setView("cards")}
          >
            <LayoutList className="size-4" aria-hidden="true" />
            Cards
          </button>
          <button
            type="button"
            className={cn(view === "map" ? primaryActionClass : secondaryActionClass)}
            aria-pressed={view === "map"}
            onClick={() => setView("map")}
          >
            <Waypoints className="size-4" aria-hidden="true" />
            Connection map
          </button>
        </div>
      </div>

      {rows.length === 0 && !error ? (
        <EmptyRelationships />
      ) : visible.length === 0 ? (
        <p className="rounded-xl border border-dashed border-border-strong bg-surface-sunken px-4 py-8 text-body text-muted-foreground">
          No connections match this filter.
        </p>
      ) : view === "cards" ? (
        <ul className="flex flex-col gap-4">
          {visible.map((row) => (
            <li key={row.id}>
              <RelationshipCard row={row} busy={busy} onAction={(path) => void run(path)} />
            </li>
          ))}
        </ul>
      ) : (
        <RelationshipConnectionMap
          graph={graph}
          visible={visible}
          selected={selected}
          busy={busy}
          onSelect={setSelected}
          onAction={(path) => void run(path)}
        />
      )}

      <div className="rounded-xl border border-border bg-card">
        <button
          type="button"
          className="flex w-full cursor-pointer items-center justify-between gap-3 px-5 py-4 text-left"
          aria-expanded={governanceOpen}
          aria-controls={governanceId}
          onClick={() => setGovernanceOpen((open) => !open)}
        >
          <span>
            <span className="block text-h4 text-card-foreground">Advanced relationship tools</span>
            <span className="mt-1 block text-body-sm text-muted-foreground">
              Discover candidates, revalidate evidence, and approve or reject connections. These actions do not bypass
              backend approval or execution safeguards.
            </span>
          </span>
          <ChevronDown
            className={cn("size-5 shrink-0 text-muted-foreground transition-transform duration-fast", governanceOpen && "rotate-180")}
            aria-hidden="true"
          />
        </button>
        {governanceOpen ? (
          <div id={governanceId} className="border-t border-border px-5 py-4">
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                className={secondaryActionClass}
                disabled={busy}
                onClick={() => void run("/api/relay/relationships/discover")}
              >
                Discover candidates
              </button>
              <button
                type="button"
                className={secondaryActionClass}
                disabled={busy}
                onClick={() => void run("/api/relay/relationships/revalidate")}
              >
                Revalidate
              </button>
            </div>
            <p className="mt-3 text-caption text-muted-foreground">
              Approve and reject controls are on each connection under Technical details. Discovered candidates stay
              non-executable until approved by the existing backend rules.
            </p>
          </div>
        ) : null}
      </div>
    </section>
  );
}

function EmptyRelationships() {
  return (
    <div className="flex flex-col gap-2 rounded-xl border border-dashed border-border-strong bg-surface-sunken px-4 py-8">
      <p className="text-body text-foreground">No connections yet</p>
      <p className="max-w-xl text-body-sm text-muted-foreground">
        When datasets share identifying fields, Relay can propose connections here. Open Advanced relationship tools to
        discover candidates, then review and approve them before they can be used in answers.
      </p>
    </div>
  );
}
