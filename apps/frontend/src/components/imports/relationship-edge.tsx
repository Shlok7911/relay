"use client";

import { BaseEdge, EdgeLabelRenderer, getSmoothStepPath, type Edge, type EdgeProps } from "@xyflow/react";
import { RelationshipEdgeChip, RelationshipMultiplicityMark } from "@/components/imports/relationship-edge-chip";
import { strokeColor, type RelationshipEdgeModel } from "@/lib/imports/relationships";

export type RelationshipEdgeData = {
  model: RelationshipEdgeModel;
  [key: string]: unknown;
};

export type RelationshipFlowEdge = Edge<RelationshipEdgeData, "relationship">;

export function RelationshipEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  data,
  selected,
  markerEnd,
  style,
  interactionWidth,
}: EdgeProps<RelationshipFlowEdge>) {
  const model = data?.model;
  if (!model) return null;
  const [path, labelX, labelY] = getSmoothStepPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });
  const tone = selected ? "primary" : model.stroke;
  const color = strokeColor(tone);
  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        interactionWidth={interactionWidth ?? 24}
        style={{
          ...style,
          stroke: color,
          strokeWidth: selected ? 2.5 : 1.5,
          strokeDasharray: model.dashed ? "6 4" : undefined,
        }}
      />
      <EdgeLabelRenderer>
        <div
          className="nodrag nopan absolute"
          style={{
            transform: `translate(-50%, -50%) translate(${nudge(sourceX, labelX)}px, ${nudge(sourceY, labelY)}px)`,
            pointerEvents: "none",
          }}
        >
          <RelationshipMultiplicityMark mark={model.sourceMark} end="source" />
        </div>
        <div
          className="nodrag nopan absolute"
          style={{
            transform: `translate(-50%, -50%) translate(${nudge(targetX, labelX)}px, ${nudge(targetY, labelY)}px)`,
            pointerEvents: "none",
          }}
        >
          <RelationshipMultiplicityMark mark={model.targetMark} end="target" />
        </div>
        <div
          className="nodrag nopan absolute"
          style={{
            transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
            pointerEvents: "none",
          }}
        >
          <RelationshipEdgeChip model={model} selected={selected === true} />
        </div>
      </EdgeLabelRenderer>
    </>
  );
}

function nudge(from: number, toward: number): number {
  const delta = toward - from;
  if (delta === 0) return from;
  const distance = Math.min(Math.abs(delta) / 2, 28);
  return from + Math.sign(delta) * distance;
}
