import { cn } from "@/lib/cn";
import type { RelationshipEdgeModel, StrokeToken } from "@/lib/imports/relationships";

const BORDER: Record<StrokeToken, string> = {
  info: "border-info",
  warning: "border-warning",
  success: "border-success",
  muted: "border-border text-muted-foreground",
  danger: "border-danger",
  primary: "border-primary",
};

export function RelationshipMultiplicityMark({ mark, end }: { mark: string; end: "source" | "target" }) {
  return (
    <span
      data-relationship-mark={end}
      className="inline-flex h-6 min-w-6 items-center justify-center rounded-full border border-border bg-card px-1 text-caption text-card-foreground shadow-sm"
    >
      {mark}
    </span>
  );
}

export function RelationshipEdgeChip({ model, selected }: { model: RelationshipEdgeModel; selected: boolean }) {
  const tone: StrokeToken = selected ? "primary" : model.stroke;
  return (
    <span
      data-relationship-chip
      className={cn(
        "block max-w-xs rounded-md border px-2 py-1 text-center text-caption text-card-foreground shadow-sm",
        selected ? "bg-accent" : "bg-card",
        BORDER[tone],
      )}
    >
      <span className="block">{model.cardinalityLabel}</span>
      <span className="block">{model.fieldLabel}</span>
      {model.via ? <span className="block">via {model.via}</span> : null}
      {model.includedInManyToMany ? <span className="block">Included in N:M</span> : null}
      <span className="block">{model.statusLabel}</span>
      {model.edited ? <span className="block">Edited</span> : null}
    </span>
  );
}
