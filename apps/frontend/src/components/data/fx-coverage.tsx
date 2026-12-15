"use client";

import { useEffect, useState } from "react";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import { readRelayFailure } from "@/lib/api/errors";
import { parseFxCoverage, type FxCoverage } from "@/lib/data/parse";

const PURPOSES = [
  { id: "informational", label: "Informational conversion" },
  { id: "management_reporting", label: "Management reporting" },
  { id: "financial_reporting", label: "Financial reporting (not an accounting valuation)" },
  { id: "accounting", label: "Accounting valuation" },
  { id: "settlement", label: "Settlement amount" },
] as const;

function rateMeaning(rateType: string): string {
  switch (rateType) {
    case "reference":
      return "Reference rate. Suitable for information and management reporting. Not an accounting value or a settlement quote.";
    case "official_buy":
      return "Official published buy rate. Not a sell rate, a settlement quote, or an accounting value.";
    case "official_buy_cross":
      return "Official buy rate derived inside Qatar Central Bank. Not a rate from another provider.";
    case "official_sell":
      return "Official published sell rate. Relay does not treat this as a buy rate.";
    case "indicative":
      return "Indicative rate. Not a settlement quote or an accounting value.";
    case "settlement":
      return "Settlement rate. Used only when this workspace has configured settlement valuation.";
    case "accounting_approved":
      return "Accounting-approved rate. Used only when this workspace has configured accounting valuation.";
    default:
      return rateType;
  }
}

function purposeMeaning(purpose: string): string {
  return PURPOSES.find((item) => item.id === purpose)?.label ?? purpose;
}

export function FxCoveragePanel() {
  const [coverage, setCoverage] = useState<FxCoverage | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [preferred, setPreferred] = useState("frankfurter");
  const [fallback, setFallback] = useState(false);
  const [indicative, setIndicative] = useState(true);
  const [purpose, setPurpose] = useState("management_reporting");
  const [accounting, setAccounting] = useState(false);
  const [settlement, setSettlement] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void fetch("/api/relay/datasets/fx-coverage", { cache: "no-store" })
      .then(async (response) => {
        if (!response.ok) {
          const failure = await readRelayFailure(response);
          if (!cancelled) setNotice(failure.message);
          return;
        }
        const parsed = parseFxCoverage(await response.json());
        if (!cancelled) {
          if (!parsed) setNotice("The FX coverage response was not recognised.");
          else applyCoverage(parsed);
        }
      })
      .catch(() => {
        if (!cancelled) setNotice("The workspace service could not be reached.");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  function applyCoverage(parsed: FxCoverage) {
    setCoverage(parsed);
    setPreferred(parsed.preferred_provider);
    setFallback(parsed.allow_fallback);
    setIndicative(parsed.allow_indicative);
    setPurpose(parsed.default_valuation_purpose);
    setAccounting(parsed.accounting_configured);
    setSettlement(parsed.settlement_configured);
  }

  async function save() {
    setBusy(true);
    setNotice(null);
    const allowed = ["reference", "official_buy", "official_buy_cross"];
    if (accounting) allowed.push("accounting_approved");
    if (settlement) allowed.push("settlement");
    try {
      const response = await fetch("/api/relay/datasets/fx-policy", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          preferred_provider: preferred,
          allow_fallback: fallback,
          allow_indicative: indicative,
          allow_triangulation: false,
          default_valuation_purpose: purpose,
          accounting_configured: accounting,
          settlement_configured: settlement,
          allowed_rate_types: allowed,
        }),
      });
      if (!response.ok) {
        const failure = await readRelayFailure(response);
        setNotice(failure.message);
        return;
      }
      const parsed = parseFxCoverage(await response.json());
      if (!parsed) {
        setNotice("The FX policy response was not recognised. The previous policy is still what this page can show.");
        return;
      }
      applyCoverage(parsed);
      setNotice(
        `Saved. Effective policy: ${parsed.preferred_provider} preferred, fallback ${
          parsed.allow_fallback ? "on" : "off"
        }, indicative conversions ${parsed.allow_indicative ? "allowed" : "not allowed"}, triangulation ${
          parsed.triangulation_status
        }, accounting valuation ${parsed.accounting_configured ? "configured" : "not configured"}, settlement ${
          parsed.settlement_configured ? "configured" : "not configured"
        }. Default use: ${purposeMeaning(parsed.default_valuation_purpose)}.`,
      );
    } catch {
      setNotice("The workspace service could not be reached.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="fx-coverage" className="rounded-xl border border-card-border bg-card px-5 py-4 shadow-sm">
      <h2 id="fx-coverage" className="text-h4 text-card-foreground">
        FX coverage
      </h2>
      <p className="mt-1 text-body-sm text-muted-foreground">
        Stored exchange rates and the rules for how this workspace may use them. Provider credentials stay on the
        server. A reporting currency is not an accounting policy, and an official buy rate is not a settlement quote.
      </p>
      {coverage ? (
        <div className="mt-3 flex flex-col gap-3">
          <p className="text-body-sm text-foreground">
            Preferred provider: <span className="font-medium">{coverage.preferred_provider}</span>
            {coverage.policy_origin === "workspace" ? " (workspace setting)" : " (system default)"}
            {coverage.allow_fallback ? " · fallback enabled" : " · no silent fallback"}
          </p>
          <p className="text-body-sm text-foreground">
            Triangulation: not used. Relay does not combine Qatar Central Bank and Frankfurter into one rate. A pair
            such as QAR to SGD stays unavailable unless one provider publishes it.
          </p>
          <p className="text-body-sm text-foreground">
            Configured uses:{" "}
            {coverage.allowed_valuation_purposes.length > 0
              ? coverage.allowed_valuation_purposes.map(purposeMeaning).join(", ")
              : "none"}
            . Accounting-grade valuation is {coverage.accounting_configured ? "configured" : "not configured"}.
            Settlement quotes are {coverage.settlement_configured ? "configured" : "not configured"}.
          </p>
          {coverage.providers.map((provider) => (
            <article key={provider.name} className="rounded-lg border border-border bg-surface-secondary px-3 py-3">
              <h3 className="text-body text-foreground">{provider.name}</h3>
              <p className="mt-1 text-body-sm text-muted-foreground">
                {provider.latest_observation
                  ? `Latest observation ${provider.latest_observation}`
                  : "No observations stored"}
                {provider.last_success_at ? ` · last success ${provider.last_success_at}` : ""}
                {provider.last_status ? ` · last run ${provider.last_status}` : ""}
              </p>
              <ul className="mt-2 flex flex-col gap-1">
                {provider.rate_types.map((rateType) => (
                  <li key={rateType} className="text-body-sm text-foreground">
                    {rateMeaning(rateType)}
                  </li>
                ))}
              </ul>
              <p className="mt-1 text-body-sm text-foreground">
                Currencies: {provider.currencies.length > 0 ? provider.currencies.join(", ") : "none stored"}
              </p>
              {provider.missing_pairs.length > 0 ? (
                <p className="mt-1 text-body-sm text-foreground">
                  Missing or not published here: {provider.missing_pairs.join(", ")}
                </p>
              ) : null}
              {provider.unsupported_currencies.length > 0 ? (
                <p className="mt-1 text-body-sm text-foreground">
                  Not in the stored set: {provider.unsupported_currencies.join(", ")}
                </p>
              ) : null}
              {provider.last_error ? <p className="mt-1 text-body-sm text-foreground">{provider.last_error}</p> : null}
            </article>
          ))}
          {coverage.triangulation_requirements.length > 0 ? (
            <details className="text-body-sm text-foreground">
              <summary className="cursor-pointer text-muted-foreground">
                What would be required before triangulation could be turned on
              </summary>
              <ul className="mt-2 flex list-disc flex-col gap-1 pl-5">
                {coverage.triangulation_requirements.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </details>
          ) : null}
          <form
            className="flex flex-col gap-3 rounded-lg border border-border px-3 py-3"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <h3 className="text-body text-foreground">Workspace FX policy</h3>
            <p className="text-body-sm text-muted-foreground">
              Saving replaces the policy only after the server accepts it. An invalid choice leaves the stored policy
              unchanged. Choosing accounting or settlement as the default makes ordinary spend questions wait for that
              kind of rate.
            </p>
            <label className="flex max-w-sm flex-col gap-1 text-caption text-muted-foreground">
              Preferred provider
              <select
                className="h-10 rounded-lg border border-input bg-surface px-3 text-body text-foreground"
                value={preferred}
                disabled={busy}
                onChange={(event) => setPreferred(event.target.value)}
              >
                <option value="frankfurter">Frankfurter reference rates</option>
                <option value="qcb">Qatar Central Bank official buy rates</option>
              </select>
            </label>
            <label className="flex items-center gap-2 text-body-sm text-foreground">
              <input type="checkbox" checked={fallback} disabled={busy} onChange={(event) => setFallback(event.target.checked)} />
              Allow fallback to the other provider when the preferred one has no rate
            </label>
            <label className="flex items-center gap-2 text-body-sm text-foreground">
              <input
                type="checkbox"
                checked={indicative}
                disabled={busy}
                onChange={(event) => setIndicative(event.target.checked)}
              />
              Allow indicative conversions, including current-rate equivalents
            </label>
            <label className="flex max-w-lg flex-col gap-1 text-caption text-muted-foreground">
              Default valuation use
              <select
                className="h-10 rounded-lg border border-input bg-surface px-3 text-body text-foreground"
                value={purpose}
                disabled={busy}
                onChange={(event) => setPurpose(event.target.value)}
              >
                {PURPOSES.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-2 text-body-sm text-foreground">
              <input
                type="checkbox"
                checked={accounting}
                disabled={busy}
                onChange={(event) => setAccounting(event.target.checked)}
              />
              Accounting-grade valuation is configured. A real accounting-approved rate is still required.
            </label>
            <label className="flex items-center gap-2 text-body-sm text-foreground">
              <input
                type="checkbox"
                checked={settlement}
                disabled={busy}
                onChange={(event) => setSettlement(event.target.checked)}
              />
              Settlement valuation is configured. A settlement rate source is still required.
            </label>
            <p className="text-body-sm text-muted-foreground">
              Cross-provider triangulation cannot be enabled here.
            </p>
            <button type="submit" className={secondaryActionClass} disabled={busy}>
              {busy ? "Saving…" : "Save FX policy"}
            </button>
          </form>
        </div>
      ) : null}
      {notice ? <p className="mt-3 text-body-sm text-muted-foreground">{notice}</p> : null}
    </section>
  );
}
