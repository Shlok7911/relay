"use client";

import { useEffect, useState } from "react";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import { readRelayFailure } from "@/lib/api/errors";
import { parseReportingCurrency, type ReportingCurrency } from "@/lib/data/parse";

export function ReportingCurrencyControl() {
  const [config, setConfig] = useState<ReportingCurrency | null>(null);
  const [selected, setSelected] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void fetch("/api/relay/datasets/reporting-currency", { cache: "no-store" })
      .then(async (response) => {
        if (!response.ok || cancelled) return;
        const parsed = parseReportingCurrency(await response.json());
        if (parsed && !cancelled) {
          setConfig(parsed);
          setSelected(parsed.currency_code ?? "");
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  async function save() {
    setBusy(true);
    setNotice(null);
    try {
      const response = await fetch("/api/relay/datasets/reporting-currency", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ currency_code: selected || null }),
      });
      if (!response.ok) {
        const failure = await readRelayFailure(response);
        setNotice(failure.message);
        return;
      }
      const parsed = parseReportingCurrency(await response.json());
      if (!parsed) {
        setNotice("The reporting currency response was not recognised.");
        return;
      }
      setConfig(parsed);
      setSelected(parsed.currency_code ?? "");
      setNotice(
        parsed.status === "configured"
          ? `${parsed.currency_code} is the workspace default reporting currency. Explicit questions still win.`
          : "No default reporting currency is set. Mixed-currency totals will not be combined.",
      );
    } catch {
      setNotice("The workspace service could not be reached.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="reporting-currency" className="rounded-xl border border-card-border bg-card px-5 py-4 shadow-sm">
      <h2 id="reporting-currency" className="text-h4 text-card-foreground">
        Default reporting currency
      </h2>
      <p className="mt-1 text-body-sm text-muted-foreground">
        Optional. Used only when a financial question does not name a reporting currency. Source dataset currencies
        are never overwritten, and an explicit currency in the question always wins.
      </p>
      <div className="mt-3 flex flex-wrap items-end gap-3">
        <label className="flex min-w-40 flex-col gap-1 text-caption text-muted-foreground">
          ISO 4217 code
          <input
            className="h-10 rounded-lg border border-input bg-surface px-3 text-body text-foreground"
            value={selected}
            maxLength={3}
            disabled={busy}
            placeholder="USD"
            onChange={(event) => setSelected(event.target.value.toUpperCase())}
          />
        </label>
        <button type="button" className={secondaryActionClass} disabled={busy} onClick={() => void save()}>
          {busy ? "Saving…" : "Save"}
        </button>
        {config?.status === "configured" ? (
          <p className="text-body-sm text-muted-foreground">
            Default: <span className="text-foreground">{config.currency_code}</span>
          </p>
        ) : null}
      </div>
      {notice ? <p className="mt-3 text-body-sm text-muted-foreground">{notice}</p> : null}
    </section>
  );
}
