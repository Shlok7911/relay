"use client";

import { useMemo } from "react";
import {
  Background,
  Controls,
  MarkerType,
  ReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { formatDatasetLabel } from "@/lib/data/dataset-labels";
import {
  relationshipFieldName,
  relationshipStatusLabel,
  relationshipStatusTone,
  type GovernedRelationship,
  type RelationshipGraph,
  type RelationshipStatusTone,
} from "@/lib/data/relationships";
import { RelationshipCard } from "@/components/data/relationship-card";

const EDGE_COLOR: Record<RelationshipStatusTone, string> = {
  success: "#0f6e6e",
  warning: "#8a5a00",
  danger: "#8d3b3b",
  muted: "#6b7280",
  info: "#1d4e89",
};

export function RelationshipConnectionMap({
  graph,
  visible,
  selected,
  busy,
  onSelect,
  onAction,
}: {
  graph: RelationshipGraph | null;
  visible: GovernedRelationship[];
  selected: string | null;
  busy: boolean;
  onSelect: (id: string) => void;
  onAction: (path: string) => void;
}) {
  const current = visible.find((row) => row.id === selected) ?? null;

  const nodes = useMemo<Node[]>(() => {
    const tables = graph?.nodes ?? [];
    return tables.map((node, index) => ({
      id: node.table_id,
      position: { x: (index % 4) * 240, y: Math.floor(index / 4) * 150 },
      data: { label: `${formatDatasetLabel(node.dataset_name)}\n${node.table_name}` },
      style: {
        width: 210,
        borderRadius: 12,
        border: "1px solid var(--border)",
        background: "var(--card)",
        color: "var(--foreground)",
        fontSize: 13,
        padding: 10,
        whiteSpace: "pre-line" as const,
      },
    }));
  }, [graph]);

  const edges = useMemo<Edge[]>(() => {
    return visible.map((row) => {
      const tone = relationshipStatusTone(row);
      const color = EDGE_COLOR[tone];
      const field = relationshipFieldName(row, "source");
      return {
        id: row.id,
        source: row.source_table_id,
        target: row.target_table_id,
        label: `${field} · ${relationshipStatusLabel(row)}`,
        markerEnd: { type: MarkerType.ArrowClosed, color },
        style: { stroke: color },
        selected: selected === row.id,
      };
    });
  }, [visible, selected]);

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
      <div className="h-[480px] overflow-hidden rounded-xl border border-border bg-surface">
        {graph && nodes.length > 0 ? (
          <ReactFlow
            nodes={nodes}
            edges={edges}
            fitView
            nodesDraggable={false}
            nodesConnectable={false}
            elementsSelectable
            onEdgeClick={(_, edge) => onSelect(edge.id)}
            proOptions={{ hideAttribution: true }}
          >
            <Background />
            <Controls showInteractive={false} />
          </ReactFlow>
        ) : (
          <p className="flex h-full items-center justify-center px-4 text-body text-muted-foreground">
            The connection map is unavailable for this workspace right now. Use Cards view instead.
          </p>
        )}
      </div>
      <aside className="flex max-h-[480px] flex-col gap-3 overflow-auto rounded-xl border border-border bg-card p-4 text-body text-foreground">
        <p className="text-body-sm text-muted-foreground">
          Select a connection on the map to review it. Status still comes from the governed catalog.
        </p>
        {current ? (
          <RelationshipCard row={current} busy={busy} onAction={onAction} />
        ) : (
          <p className="text-muted-foreground">No connection selected.</p>
        )}
      </aside>
    </div>
  );
}
