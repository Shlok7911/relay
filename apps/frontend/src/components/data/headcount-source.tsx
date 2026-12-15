"use client";

import { useEffect, useState } from "react";
import { secondaryActionClass } from "@/components/imports/imports-layout";
import { readRelayFailure } from "@/lib/api/errors";
import { formatDatasetLabel } from "@/lib/data/dataset-labels";
import {
  parseHeadcountSource,
  type DatasetSummary,
  type HeadcountSource,
} from "@/lib/data/parse";

export function HeadcountSourceControl({ datasets }: { datasets: DatasetSummary[] }) {
  const [source, setSource] = useState<HeadcountSource | null>(null);
  const [selected, setSelected] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void fetch("/api/relay/datasets/headcount-source", { cache: "no-store" })
      .then(async (response) => {
        if (!response.ok || cancelled) return;
        const parsed = parseHeadcountSource(await response.json());
        if (parsed && !cancelled) {
          setSource(parsed);
          setSelected(parsed.dataset_id ?? "");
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
      const response = await fetch("/api/relay/datasets/headcount-source", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ dataset_id: selected || null }),
      });
      if (!response.ok) {
        const failure = await readRelayFailure(response);
        setNotice(failure.message);
        return;
      }
      const parsed = parseHeadcountSource(await response.json());
      if (!parsed) {
        setNotice("The headcount source response was not recognised.");
        return;
      }
      setSource(parsed);
      setSelected(parsed.dataset_id ?? "");
      setNotice(
        parsed.status === "configured"
          ? `${parsed.dataset_name ?? "That dataset"} is now the authoritative headcount source.`
          : "No authoritative headcount source is set. Unqualified headcount questions will ask which roster to use.",
      );
    } catch {
      setNotice("The workspace service could not be reached.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="headcount-source" className="rounded-xl border border-card-border bg-card px-5 py-4 shadow-sm">
      <h2 id="headcount-source" className="text-h4 text-card-foreground">
        Authoritative headcount source
      </h2>
      <p className="mt-1 text-body-sm text-muted-foreground">
        Used only for unqualified company headcount questions. Other employee datasets stay available for explicit
        queries, and no dataset is chosen automatically. A planning baseline in a company document is not the
        employee directory, and neither is selected until you save one here.
      </p>
      {source?.status === "unavailable" && source.reason ? (
        <p role="alert" className="mt-3 rounded-lg border border-danger-border bg-danger-subtle px-3 py-2 text-body-sm text-foreground">
          {source.reason}
        </p>
      ) : null}
      <div className="mt-3 flex flex-wrap items-end gap-3">
        <label className="flex min-w-64 flex-col gap-1 text-caption text-muted-foreground">
          Headcount dataset
          <select
            className="h-10 rounded-lg border border-input bg-surface px-3 text-body text-foreground"
            value={selected}
            disabled={busy}
            onChange={(event) => setSelected(event.target.value)}
          >
            <option value="">Not configured</option>
            {datasets.map((dataset) => (
              <option key={dataset.id} value={dataset.id}>
                {formatDatasetLabel(dataset.name)}
                {source?.dataset_id === dataset.id ? " · authoritative" : ""}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className={secondaryActionClass} disabled={busy} onClick={() => void save()}>
          {busy ? "Saving…" : "Save"}
        </button>
        {source?.status === "configured" ? (
          <p className="text-body-sm text-muted-foreground">
            Authoritative:{" "}
            <span className="text-foreground">
              {source.dataset_name ? formatDatasetLabel(source.dataset_name) : source.dataset_name}
            </span>
          </p>
        ) : null}
      </div>
      {notice ? <p className="mt-3 text-body-sm text-muted-foreground">{notice}</p> : null}
    </section>
  );
}
