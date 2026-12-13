import Link from "next/link";
import { entityLabel } from "@/lib/imports/format";
import type { RelationshipEdgeModel } from "@/lib/imports/relationships";

export function EntityPanel({
  jobId,
  entityKey,
  sheetNames,
}: {
  jobId: string;
  entityKey: string;
  sheetNames: readonly string[];
}) {
  return (
    <section aria-labelledby="entity-panel-title" className="rounded-xl border border-card-border bg-card p-4 shadow-sm">
      <h2 id="entity-panel-title" className="text-h4 text-card-foreground">
        {entityLabel(entityKey)}
      </h2>
      <p className="mt-1 text-caption text-muted-foreground">{entityKey}</p>
      <h3 className="mt-4 text-body-sm text-foreground">Sheets</h3>
      {sheetNames.length === 0 ? (
        <p className="mt-2 text-body-sm text-muted-foreground">No sheet in this import is classified as this entity.</p>
      ) : (
        <ul className="mt-2 flex flex-col gap-2">
          {sheetNames.map((sheetName) => (
            <li key={sheetName}>
              <Link
                href={`/imports/${jobId}/mapping?sheet=${encodeURIComponent(sheetName)}`}
                className="text-body-sm text-link no-underline hover:underline"
              >
                {sheetName}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function RelationshipDetail({ model }: { model: RelationshipEdgeModel }) {
  return (
    <section aria-labelledby="relationship-detail-title" className="rounded-xl border border-card-border bg-card p-4 shadow-sm">
      <h2 id="relationship-detail-title" className="text-h4 text-card-foreground">
        {model.cardinalityLabel}
      </h2>
      <p className="mt-2 text-body-sm text-foreground">{model.fieldLabel}</p>
      {model.via ? <p className="mt-1 text-body-sm text-muted-foreground">via {model.via}</p> : null}
      {model.includedInManyToMany ? <p className="mt-1 text-body-sm text-muted-foreground">Included in N:M</p> : null}
      <p className="mt-3 text-body-sm text-foreground">{model.statusLabel}</p>
      {model.edited ? <p className="mt-1 text-caption text-muted-foreground">Edited</p> : null}
      {model.issueMessage ? <p className="mt-3 text-body-sm text-danger">{model.issueMessage}</p> : null}
    </section>
  );
}
