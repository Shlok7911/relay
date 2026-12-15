"use client";

import { useMemo, useState } from "react";
import {
  Background,
  Controls,
  MarkerType,
  ReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import { readRelayFailure } from "@/lib/api/errors";
import { cn } from "@/lib/cn";
import {
  parseRelationshipGraph,
  parseRelationshipList,
  queryUseLabel,
  type GovernedRelationship,
  type RelationshipGraph,
} from "@/lib/data/relationships";

const TONE: Record<string, string> = {
  approved: "#0f6e6e",
  high_confidence_candidate: "#1d4e89",
  needs_review: "#8a5a00",
  rejected: "#8d3b3b",
  stale: "#6b7280",
};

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
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState(initialError);
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState("all");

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

  const visible = rows.filter((row) => filter === "all" || row.validation_status === filter || row.approval_status === filter);
  const current = rows.find((row) => row.id === selected) ?? null;
  const nodes = useMemo<Node[]>(() => {
    const tables = graph?.nodes ?? [];
    return tables.map((node, index) => ({
      id: node.table_id,
      position: { x: (index % 4) * 240, y: Math.floor(index / 4) * 150 },
      data: { label: `${node.dataset_name} · ${node.table_name} · v${node.version_number}` },
      style: {
        width: 210,
        borderRadius: 12,
        border: "1px solid var(--border)",
        background: "var(--card)",
        color: "var(--foreground)",
        fontSize: 13,
        padding: 8,
      },
    }));
  }, [graph]);
  const edges = useMemo<Edge[]>(() => {
    return visible.map((row) => ({
      id: row.id,
      source: row.source_table_id,
      target: row.target_table_id,
      label: `${row.cardinality.replaceAll("_", " ")} · ${row.validation_status.replaceAll("_", " ")}`,
      markerEnd: { type: MarkerType.ArrowClosed, color: TONE[row.validation_status] ?? "#0f6e6e" },
      style: { stroke: TONE[row.validation_status] ?? "#0f6e6e" },
    }));
  }, [visible]);

  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-h2 text-foreground">Relationships</h2>
          <p className="text-body text-muted-foreground">
            Candidates come from profiling. Only an approved relationship can be used in a join.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" className={secondaryActionClass} disabled={busy} onClick={() => void run("/api/relay/relationships/discover")}>
            Discover candidates
          </button>
          <button type="button" className={secondaryActionClass} disabled={busy} onClick={() => void run("/api/relay/relationships/revalidate")}>
            Revalidate
          </button>
        </div>
      </div>
      {error ? (
        <p role="alert" className="rounded-xl border border-danger-border bg-danger-subtle px-4 py-3 text-body text-foreground">
          {error}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        {["all", "approved", "high_confidence_candidate", "needs_review", "rejected", "stale"].map((item) => (
          <button
            key={item}
            type="button"
            className={cn(filter === item ? primaryActionClass : secondaryActionClass)}
            onClick={() => setFilter(item)}
          >
            {item.replaceAll("_", " ")}
          </button>
        ))}
      </div>
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="h-[480px] overflow-hidden rounded-xl border border-border bg-surface">
          <ReactFlow
            nodes={nodes}
            edges={edges}
            fitView
            nodesDraggable={false}
            nodesConnectable={false}
            elementsSelectable
            onEdgeClick={(_, edge) => setSelected(edge.id)}
            proOptions={{ hideAttribution: true }}
          >
            <Background />
            <Controls showInteractive={false} />
          </ReactFlow>
        </div>
        <aside className="flex max-h-[480px] flex-col gap-3 overflow-auto rounded-xl border border-border bg-card p-4 text-body text-foreground">
          <ul className="flex flex-col gap-1">
            {visible.slice(0, 40).map((row) => (
              <li key={row.id}>
                <button
                  type="button"
                  className={cn(
                    "w-full rounded-lg px-2 py-1 text-left text-body-sm hover:bg-muted",
                    selected === row.id && "bg-muted",
                  )}
                  onClick={() => setSelected(row.id)}
                >
                  {String(row.evidence.source_dataset ?? "source")}.{String(row.evidence.source_column ?? "")}
                  {" → "}
                  {String(row.evidence.target_dataset ?? "target")}.{String(row.evidence.target_column ?? "")}
                  <span className="mt-0.5 block text-caption text-muted-foreground">
                    {row.safe_for_execution ? "Executable" : "Not executable"} · {row.cardinality.replaceAll("_", " ")} ·{" "}
                    {row.validation_status.replaceAll("_", " ")}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {current ? <Evidence row={current} busy={busy} onAction={(path) => void run(path)} /> : <p className="text-muted-foreground">Select a relationship to review its evidence.</p>}
        </aside>
      </div>
    </section>
  );
}

function Evidence({
  row,
  busy,
  onAction,
}: {
  row: GovernedRelationship;
  busy: boolean;
  onAction: (path: string) => void;
}) {
  const evidence = row.evidence;
  return (
    <div className="flex flex-col gap-3">
      <h3 className="text-h3">{String(evidence.source_column ?? "source")} → {String(evidence.target_column ?? "target")}</h3>
      <p className="text-body-sm text-muted-foreground">{row.explanation}</p>
      <dl className="grid grid-cols-2 gap-2 text-body-sm">
        <dt>Cardinality</dt><dd>{row.cardinality.replaceAll("_", "-")}</dd>
        <dt>Confidence</dt><dd>{row.confidence}</dd>
        <dt>Coverage</dt><dd>{String(evidence.referential_coverage ?? "—")}</dd>
        <dt>Overlap</dt><dd>{String(evidence.overlap_count ?? "—")}</dd>
        <dt>Null rate</dt><dd>{String(evidence.source_null_percentage ?? "—")}</dd>
        <dt>Fan-out</dt><dd>{row.fan_out_risk}</dd>
        <dt>Approval</dt><dd>{row.approval_status}</dd>
        <dt>Validation</dt><dd>{row.validation_status}</dd>
        <dt>Queries</dt><dd>{row.safe_for_execution ? "Executable" : "Blocked"}</dd>
        <dt>Decision</dt><dd>{row.decision_actor ? `${row.decision_actor}` : "—"}</dd>
      </dl>
      <p className="text-body-sm text-muted-foreground">{queryUseLabel(row)}</p>
      {row.decision_at ? <p className="text-caption text-muted-foreground">Decision recorded {row.decision_at}.</p> : null}
      {Array.isArray(evidence.warnings) ? (
        <ul className="list-disc pl-4 text-body-sm text-muted-foreground">
          {evidence.warnings.map((item) => (
            <li key={String(item)}>{String(item)}</li>
          ))}
        </ul>
      ) : null}
      <div className="flex gap-2">
        <button type="button" className={primaryActionClass} disabled={busy || row.validation_status === "stale" || row.fan_out_risk === "unsafe"} onClick={() => onAction(`/api/relay/relationships/${row.id}/approve`)}>
          Approve
        </button>
        <button type="button" className={secondaryActionClass} disabled={busy} onClick={() => onAction(`/api/relay/relationships/${row.id}/reject`)}>
          Reject
        </button>
      </div>
    </div>
  );
}
