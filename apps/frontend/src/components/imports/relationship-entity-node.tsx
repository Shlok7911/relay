"use client";

import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";
import { cn } from "@/lib/cn";

export type EntityNodeData = {
  label: string;
  entityKey: string;
  [key: string]: unknown;
};

export type EntityFlowNode = Node<EntityNodeData, "entity">;

export function RelationshipEntityCard({
  label,
  entityKey,
  selected,
}: {
  label: string;
  entityKey: string;
  selected: boolean;
}) {
  return (
    <div
      className={cn(
        "min-h-[72px] w-full rounded-xl border px-3 py-3 text-card-foreground shadow-sm",
        selected ? "border-ring bg-accent" : "border-card-border bg-card",
      )}
    >
      <span className="block text-body">{label}</span>
      <span className="mt-1 block text-caption text-muted-foreground">{entityKey}</span>
    </div>
  );
}

export function RelationshipEntityNode({ data, selected }: NodeProps<EntityFlowNode>) {
  return (
    <>
      <Handle id="in" type="target" position={Position.Left} isConnectable={false} />
      <Handle id="out" type="source" position={Position.Right} isConnectable={false} />
      <Handle id="loop-out" type="source" position={Position.Top} isConnectable={false} />
      <Handle id="loop-in" type="target" position={Position.Bottom} isConnectable={false} />
      <RelationshipEntityCard label={data.label} entityKey={data.entityKey} selected={selected === true} />
    </>
  );
}
