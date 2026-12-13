import { entityLabel } from "@/lib/imports/format";
import type { EntityCount } from "@/lib/imports/plan";
import { formatCount } from "@/lib/overview/format";

export function CountCard({
  label,
  value,
  detail,
}: {
  label: string;
  value: number;
  detail: string;
}) {
  return (
    <article className="rounded-xl border border-card-border bg-card p-5 shadow-sm">
      <h3 className="text-label text-muted-foreground uppercase">{label}</h3>
      <p className="mt-2 text-h2 text-card-foreground">{formatCount(value)}</p>
      <p className="mt-2 text-body-sm text-muted-foreground">{detail}</p>
    </article>
  );
}

export function EntityCounts({ entities, empty }: { entities: readonly EntityCount[]; empty: string }) {
  return (
    <section aria-label="Records by entity" className="rounded-xl border border-card-border bg-card p-5 shadow-sm">
      <h2 className="text-h4 text-card-foreground">Records by entity</h2>
      <p className="mt-1 text-body-sm text-muted-foreground">These counts are inserts only.</p>
      {entities.length === 0 ? (
        <p className="mt-3 text-body text-foreground">{empty}</p>
      ) : (
        <dl className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
          {entities.map((entity) => (
            <div key={entity.entity_type}>
              <dt className="text-caption text-muted-foreground">{entityLabel(entity.entity_type)}</dt>
              <dd className="mt-1 text-body text-foreground">{formatCount(entity.count)}</dd>
            </div>
          ))}
        </dl>
      )}
    </section>
  );
}

export function SkippedSheets({ sheets }: { sheets: readonly string[] }) {
  return (
    <section aria-label="Skipped sheets" className="rounded-xl border border-card-border bg-card p-5 shadow-sm">
      <h2 className="text-h4 text-card-foreground">Skipped sheets</h2>
      {sheets.length === 0 ? (
        <p className="mt-2 text-body text-foreground">No sheets were skipped.</p>
      ) : (
        <ul className="mt-3 flex flex-col gap-2">
          {sheets.map((sheet) => (
            <li key={sheet} className="text-body text-foreground">
              {sheet}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
