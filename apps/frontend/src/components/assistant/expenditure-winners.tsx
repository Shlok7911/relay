import { formatMetricValue, type ResultColumn } from "@/lib/assistant/structured";

type WinnerRow = Record<string, unknown>;

export type ExpenditureWinnerGroup = {
  source: string;
  metric: string;
  currency: string;
  version: string;
  tied: boolean;
  amount: string;
  periods: string[];
};

const REQUIRED = ["source", "metric", "currency", "period", "amount"] as const;

export function expenditureWinnerGroups(
  columns: Pick<ResultColumn, "key">[],
  rows: WinnerRow[],
): ExpenditureWinnerGroup[] | null {
  const keys = new Set(columns.map((column) => column.key));
  if (rows.length === 0 || REQUIRED.some((key) => !keys.has(key))) return null;
  const groups = new Map<string, ExpenditureWinnerGroup>();
  for (const row of rows) {
    const source = text(row.source);
    const metric = text(row.metric);
    const currency = text(row.currency);
    const period = text(row.period);
    const amount = text(row.amount);
    if (!source || !metric || !currency || !period || !amount) return null;
    const id = `${source}\u0000${metric}\u0000${currency}`;
    const current = groups.get(id);
    if (!current) {
      groups.set(id, {
        source,
        metric,
        currency,
        version: text(row.version),
        tied: text(row.tie).toLowerCase() === "yes",
        amount,
        periods: [period],
      });
      continue;
    }
    if (current.amount !== amount) return null;
    current.periods.push(period);
    current.tied = true;
  }
  return [...groups.values()];
}

export function ExpenditureWinnerCards({ groups }: { groups: ExpenditureWinnerGroup[] }) {
  return (
    <div className="mt-4 grid grid-cols-1 gap-3">
      {groups.map((group) => (
        <article
          key={`${group.source}-${group.metric}-${group.currency}`}
          className="rounded-lg border border-border border-l-4 border-l-primary bg-surface-secondary px-3 py-3"
        >
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="text-body font-semibold text-foreground">{group.source}</h3>
            <p className="text-caption font-medium uppercase tracking-wide text-primary">{group.currency}</p>
          </div>
          <p className="mt-1 text-caption text-muted-foreground">{group.metric}</p>
          <p className="mt-2 text-h4 font-semibold text-foreground">
            {formatMetricValue(group.amount, null)}
          </p>
          <p className="mt-1 text-body-sm text-foreground">
            {group.tied ? "Tied quarters: " : "Winning period: "}
            {group.periods.join(", ")}
          </p>
          {group.version ? <p className="mt-2 text-caption text-muted-foreground">{group.version}</p> : null}
        </article>
      ))}
    </div>
  );
}

function text(value: unknown): string {
  if (value === null || value === undefined) return "";
  return String(value).trim();
}
