"use client";

import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import {
  Controls,
  MarkerType,
  ReactFlow,
  useReactFlow,
  type OnNodesChange,
  type OnSelectionChangeFunc,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { EntityPanel, RelationshipDetail } from "@/components/imports/entity-panel";
import { RelationshipEdge, type RelationshipFlowEdge } from "@/components/imports/relationship-edge";
import { RelationshipEntityNode, type EntityFlowNode } from "@/components/imports/relationship-entity-node";
import { RelationshipToolbar } from "@/components/imports/relationship-toolbar";
import { entityLabel } from "@/lib/imports/format";
import { mappingMode } from "@/lib/imports/mapping";
import { layoutRelationships } from "@/lib/imports/relationship-layout";
import {
  canvasEntities,
  layoutDefinitions,
  relationshipEdgeModels,
  requestRelationshipDefinitions,
  requestRelationshipResolution,
  strokeColor,
  type ClassifiedSheet,
  type RelationshipDefinitionList,
  type RelationshipSummary,
} from "@/lib/imports/relationships";
import type { ImportJob } from "@/lib/imports/types";
import { useTheme } from "@/components/theme/theme-provider";

const nodeTypes = { entity: RelationshipEntityNode };
const edgeTypes = { relationship: RelationshipEdge };

export function RelationshipCanvas({
  job,
  sheets,
  initialDefinitions,
}: {
  job: ImportJob;
  sheets: ClassifiedSheet[];
  initialDefinitions: RelationshipDefinitionList;
}) {
  const mode = mappingMode(job.status);
  const { resolved } = useTheme();
  const [definitions, setDefinitions] = useState(initialDefinitions);
  const [summary, setSummary] = useState<RelationshipSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showRejected, setShowRejected] = useState(false);
  const [selectedEntity, setSelectedEntity] = useState<string | null>(null);
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);
  const busyRef = useRef(false);

  const entities = useMemo(() => canvasEntities(sheets), [sheets]);
  const layout = useMemo(
    () =>
      layoutRelationships({
        entities: entities.map((entity) => entity.key),
        definitions: layoutDefinitions(definitions),
        entityOrder: definitions.entity_order,
      }),
    [entities, definitions],
  );
  const layoutKey = layout.map((node) => `${node.entity}@${node.x},${node.y}`).join("|");
  const edges = useMemo(
    () => relationshipEdgeModels(definitions, sheets, showRejected),
    [definitions, sheets, showRejected],
  );
  const selectedEntityRecord = entities.find((entity) => entity.key === selectedEntity) ?? null;
  const selectedEdge = edges.find((edge) => edge.id === selectedEdgeId) ?? null;

  async function run(work: () => Promise<string | null>) {
    if (mode !== "confirmed" || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    try {
      const message = await work();
      if (message) setError(message);
    } catch {
      setError("The workspace service could not be reached.");
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  function onDetect() {
    const revision = definitions.mapping_revision;
    void run(async () => {
      const result = await requestRelationshipDefinitions(job.id, "detect", revision);
      if (!result.ok) return result.message;
      setDefinitions(result.data);
      setSummary(null);
      setSelectedEdgeId((selected) => (selected && result.data.definitions.some((definition) => definition.id === selected) ? selected : null));
      return null;
    });
  }

  function onValidate() {
    const revision = definitions.mapping_revision;
    void run(async () => {
      const result = await requestRelationshipDefinitions(job.id, "validate", revision);
      if (!result.ok) return result.message;
      setDefinitions(result.data);
      return null;
    });
  }

  function onResolve() {
    void run(async () => {
      const result = await requestRelationshipResolution(job.id);
      if (!result.ok) return result.message;
      setSummary(result.data);
      return null;
    });
  }

  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.key === "Escape") {
      setPanelOpen(false);
      setSelectedEdgeId(null);
      return;
    }
    if (event.key !== "Enter" || !selectedEntity || selectedEdgeId) return;
    if (event.target instanceof Element && event.target.closest("button, a, input, textarea, select, label")) return;
    event.preventDefault();
    setPanelOpen(true);
  }

  const onSelectionChange: OnSelectionChangeFunc<EntityFlowNode, RelationshipFlowEdge> = ({ nodes, edges: selectedEdges }) => {
    const edge = selectedEdges[0];
    const edgeId = edge ? (edge.data?.model.selectsId ?? edge.id) : null;
    const entityId = edgeId ? null : (nodes[0]?.id ?? null);
    setSelectedEdgeId((current) => (current === edgeId ? current : edgeId));
    setSelectedEntity((current) => (current === entityId ? current : entityId));
    if (edgeId) setPanelOpen(false);
  };

  return (
    <section aria-label="Relationships" className="flex flex-col gap-4" onKeyDown={onKeyDown}>
      <p className="sr-only">Use arrow keys to move between entities. Enter opens the entity panel. Escape closes it.</p>
      <RelationshipToolbar
        mode={mode}
        definitions={definitions}
        busy={busy}
        error={error}
        summary={summary}
        showRejected={showRejected}
        onShowRejected={setShowRejected}
        onDetect={onDetect}
        onValidate={onValidate}
        onResolve={onResolve}
      />
      <div className="flex flex-col gap-4 lg:grid lg:grid-cols-[minmax(0,1fr)_24rem] lg:items-start">
        <div className="relay-flow h-[28rem] min-h-[28rem] w-full overflow-hidden rounded-xl border border-card-border bg-background lg:h-[36rem]">
          <RelationshipFlow
            key={layoutKey}
            layout={layout}
            entities={entities}
            edges={edges}
            selectedEntity={selectedEdgeId ? null : selectedEntity}
            selectedEdgeId={selectedEdgeId}
            colorMode={resolved}
            onSelectionChange={onSelectionChange}
            onNodeClick={(entityId) => {
              setSelectedEntity(entityId);
              setSelectedEdgeId(null);
              setPanelOpen(true);
            }}
            onEdgeClick={(edgeId) => {
              setSelectedEdgeId(edgeId);
              setSelectedEntity(null);
              setPanelOpen(false);
            }}
            onPaneClick={() => {
              setSelectedEntity(null);
              setSelectedEdgeId(null);
              setPanelOpen(false);
            }}
          />
          <FlowChrome />
        </div>
        <div className="w-full lg:w-96">
          {selectedEdge ? (
            <RelationshipDetail model={selectedEdge} />
          ) : panelOpen && selectedEntityRecord ? (
            <EntityPanel jobId={job.id} entityKey={selectedEntityRecord.key} sheetNames={selectedEntityRecord.sheets} />
          ) : (
            <p className="rounded-xl border border-card-border bg-card p-4 text-body-sm text-muted-foreground shadow-sm">
              Select an entity to see the sheets classified as that entity.
            </p>
          )}
        </div>
      </div>
    </section>
  );
}

function RelationshipFlow({
  layout,
  entities,
  edges,
  selectedEntity,
  selectedEdgeId,
  colorMode,
  onSelectionChange,
  onNodeClick,
  onEdgeClick,
  onPaneClick,
}: {
  layout: ReturnType<typeof layoutRelationships>;
  entities: ReturnType<typeof canvasEntities>;
  edges: ReturnType<typeof relationshipEdgeModels>;
  selectedEntity: string | null;
  selectedEdgeId: string | null;
  colorMode: "light" | "dark";
  onSelectionChange: OnSelectionChangeFunc<EntityFlowNode, RelationshipFlowEdge>;
  onNodeClick: (entityId: string) => void;
  onEdgeClick: (edgeId: string) => void;
  onPaneClick: () => void;
}) {
  const [positions, setPositions] = useState(() =>
    Object.fromEntries(layout.map((node) => [node.entity, { x: node.x, y: node.y }])),
  );
  const nodes = useMemo<EntityFlowNode[]>(
    () =>
      entities.map((entity) => ({
        id: entity.key,
        type: "entity",
        position: positions[entity.key] ?? { x: 48, y: 48 },
        data: { label: entityLabel(entity.key), entityKey: entity.key },
        selected: entity.key === selectedEntity,
        draggable: true,
        selectable: true,
        connectable: false,
        style: { width: 180, background: "transparent", border: "none", boxShadow: "none", padding: 0 },
      })),
    [entities, positions, selectedEntity],
  );
  const flowEdges = useMemo<RelationshipFlowEdge[]>(
    () =>
      edges.map((model) => {
        const selected = model.id === selectedEdgeId;
        const color = strokeColor(selected ? "primary" : model.stroke);
        return {
          id: model.id,
          type: "relationship",
          source: model.source,
          target: model.target,
          sourceHandle: model.source === model.target ? "loop-out" : "out",
          targetHandle: model.source === model.target ? "loop-in" : "in",
          selected,
          selectable: true,
          deletable: false,
          reconnectable: false,
          focusable: true,
          interactionWidth: 24,
          data: { model },
          markerEnd: { type: MarkerType.ArrowClosed, color, width: 18, height: 18 },
          style: { stroke: color, strokeWidth: selected ? 2.5 : 1.5 },
          ariaLabel: [
            model.cardinalityLabel,
            model.fieldLabel,
            model.via ? `via ${model.via}` : null,
            model.includedInManyToMany ? "Included in N:M" : null,
            model.statusLabel,
            model.edited ? "Edited" : null,
            model.issueMessage,
          ]
            .filter((part): part is string => Boolean(part))
            .join(", "),
        };
      }),
    [edges, selectedEdgeId],
  );

  const onNodesChange: OnNodesChange<EntityFlowNode> = (changes) => {
    setPositions((current) => {
      let next = current;
      for (const change of changes) {
        if (change.type !== "position" || !change.position) continue;
        if (next === current) next = { ...current };
        next[change.id] = change.position;
      }
      return next;
    });
  };

  return (
    <ReactFlow
      nodes={nodes}
      edges={flowEdges}
      nodeTypes={nodeTypes}
      edgeTypes={edgeTypes}
      onNodesChange={onNodesChange}
      onSelectionChange={onSelectionChange}
      onNodeClick={(_, node) => onNodeClick(node.id)}
      onEdgeClick={(_, edge) => onEdgeClick(edge.data?.model.selectsId ?? edge.id)}
      onPaneClick={onPaneClick}
      fitView
      panOnScroll
      zoomOnScroll={false}
      zoomOnPinch
      nodesConnectable={false}
      edgesReconnectable={false}
      nodesFocusable
      edgesFocusable
      elementsSelectable
      deleteKeyCode={null}
      selectionKeyCode={null}
      multiSelectionKeyCode={null}
      forceColorMode={colorMode}
      proOptions={{ hideAttribution: false }}
      className="bg-background"
    >
      <Controls
        showInteractive={false}
        position="top-left"
        aria-label="Canvas controls"
        className="overflow-hidden rounded-lg border border-input bg-surface shadow-sm"
      />
      <FitOnLoad layoutKey={nodes.map((node) => node.id).join("|")} />
    </ReactFlow>
  );
}

function FitOnLoad({ layoutKey }: { layoutKey: string }) {
  const { fitView } = useReactFlow();
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      void fitView({ padding: 0.2 });
    });
    return () => cancelAnimationFrame(frame);
  }, [layoutKey, fitView]);
  return null;
}

function FlowChrome() {
  return (
    <style>{`
      .relay-flow .react-flow { background: var(--background); }
      .relay-flow .react-flow__node-entity {
        padding: 0;
        border: none;
        background: transparent;
        border-radius: 0;
        box-shadow: none;
      }
      .relay-flow .react-flow__handle {
        width: 1px;
        height: 1px;
        min-width: 0;
        min-height: 0;
        border: 0;
        background: transparent;
        opacity: 0;
        pointer-events: none;
      }
      .relay-flow .react-flow__controls-button {
        background: var(--surface);
        border-bottom-color: var(--input);
        fill: var(--foreground);
      }
      .relay-flow .react-flow__controls-button:hover {
        background: var(--muted);
      }
      .relay-flow .react-flow__attribution {
        background: var(--surface);
        color: var(--muted-foreground);
      }
    `}</style>
  );
}
