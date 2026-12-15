"use client";

import { useState } from "react";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { detailFromBody } from "@/lib/api/errors";
import { dispositionLabel, entityLabel, formatReviewRank, originLabel } from "@/lib/imports/format";
import type { MappingMode } from "@/lib/imports/mapping";
import type { ImportJob, MappingConfirmed } from "@/lib/imports/types";

export function MappingSettled({
  job,
  confirmed,
  mode,
}: {
  job: ImportJob;
  confirmed: MappingConfirmed | null;
  mode: MappingMode;
}) {
  if (mode === "locked") {
    return (
      <section aria-labelledby="mapping-locked" className="rounded-xl border border-card-border bg-card p-5 shadow-sm">
        <h2 id="mapping-locked" className="text-h3 text-card-foreground">
          Mapping is locked
        </h2>
        <p className="mt-2 max-w-2xl text-body text-muted-foreground">
          This import can no longer be confirmed. Mapping revision {job.mapping_revision} stays as the server left it.
        </p>
      </section>
    );
  }

  if (mode === "unavailable") {
    return (
      <section aria-labelledby="mapping-unavailable" className="rounded-xl border border-card-border bg-card p-5 shadow-sm">
        <h2 id="mapping-unavailable" className="text-h3 text-card-foreground">
          Mapping is unavailable
        </h2>
        <p className="mt-2 max-w-2xl text-body text-muted-foreground">
          This import is {job.status.replaceAll("_", " ")} and does not have a mapping step on this screen.
        </p>
      </section>
    );
  }

  const revision = confirmed?.mapping_revision ?? job.mapping_revision;
  const profileId = confirmed?.mapping_profile_id ?? job.mapping_profile_id;
  const allowPartial = confirmed?.allow_partial ?? job.allow_partial;

  return (
    <section aria-labelledby="mapping-confirmed" className="flex flex-col gap-4">
      <div className="rounded-xl border border-success-border bg-success-subtle px-5 py-5">
        <h2 id="mapping-confirmed" className="text-h3 text-foreground">
          Mappings confirmed
        </h2>
        <p className="mt-2 max-w-2xl text-body text-foreground" role="status">
          {confirmed
            ? "The server accepted these mapping decisions."
            : "Mappings for this import are confirmed. Confirmed decisions stay on the server and are not listed again after a refresh."}
        </p>
        <dl className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div>
            <dt className="text-caption text-muted-foreground">Mapping revision</dt>
            <dd className="mt-1 text-body text-foreground">{revision}</dd>
          </div>
          <div className="min-w-0">
            <dt className="text-caption text-muted-foreground">Mapping profile</dt>
            <dd className="mt-1 break-all text-mono text-foreground">{profileId ?? "None"}</dd>
          </div>
          <div>
            <dt className="text-caption text-muted-foreground">Allow partial</dt>
            <dd className="mt-1 text-body text-foreground">{allowPartial ? "Yes" : "No"}</dd>
          </div>
        </dl>
        <p className="mt-4 max-w-2xl text-body-sm text-muted-foreground">
          Relationships is available from the steps above.
          {confirmed ? " Refreshing this page keeps the confirmed status and hides this decision list." : ""}
        </p>
        <SaveProfile jobId={job.id} />
      </div>
      {confirmed ? <ConfirmedMappings confirmed={confirmed} /> : null}
    </section>
  );
}

function SaveProfile({ jobId }: { jobId: string }) {
  const [name, setName] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function save() {
    const cleaned = name.trim();
    if (!cleaned || saving) return;
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      const response = await fetch("/api/relay/mapping-profiles", {
        method: "POST",
        headers: { Accept: "application/json", "Content-Type": "application/json" },
        body: JSON.stringify({ job_id: jobId, name: cleaned }),
        cache: "no-store",
      });
      let body: unknown = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      setSaving(false);
      if (!response.ok) {
        setError(detailFromBody(body)?.message ?? "The profile could not be saved.");
        return;
      }
      setMessage(`Saved profile “${cleaned}”. The next file with this shape can use it and skip this step.`);
    } catch {
      setSaving(false);
      setError("The workspace service could not be reached.");
    }
  }

  return (
    <form
      className="mt-5 flex max-w-xl flex-col gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      <label className="text-body-sm text-foreground" htmlFor="save-profile-name">
        Save this mapping as a profile
      </label>
      <div className="flex flex-col gap-2 sm:flex-row">
        <input
          id="save-profile-name"
          className="h-10 min-w-0 flex-1 rounded-lg border border-input bg-surface px-3 text-body text-foreground"
          value={name}
          maxLength={200}
          placeholder="Northstar operations"
          onChange={(event) => setName(event.target.value)}
        />
        <button
          type="submit"
          className={`${primaryActionClass} disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground`}
          disabled={!name.trim() || saving}
        >
          {saving ? "Saving…" : "Save profile"}
        </button>
      </div>
      {message ? <p className="text-body-sm text-foreground">{message}</p> : null}
      {error ? (
        <p role="alert" className="text-body-sm text-danger">
          {error}
        </p>
      ) : null}
    </form>
  );
}

function ConfirmedMappings({ confirmed }: { confirmed: MappingConfirmed }) {
  if (confirmed.mappings.length === 0) {
    return <p className="text-body text-muted-foreground">The server confirmed the mapping and returned no mapping rows.</p>;
  }
  return (
    <div className="flex flex-col gap-3">
      <h3 className="text-h4 text-foreground">Accepted decisions</h3>
      <ul className="flex flex-col gap-3">
        {confirmed.mappings.map((mapping) => {
          const destination =
            mapping.disposition === "map" && mapping.canonical_field
              ? `${entityLabel(mapping.canonical_field)} (${mapping.canonical_entity ?? "entity"}.${mapping.canonical_field})`
              : dispositionLabel(mapping.disposition);
          return (
            <li
              key={`${mapping.sheet_name}-${mapping.source_field}`}
              className="rounded-xl border border-card-border bg-card px-4 py-3 shadow-sm"
            >
              <p className="text-body text-foreground">
                {mapping.sheet_name}
                <span className="text-muted-foreground"> · </span>
                {mapping.source_field}
              </p>
              <p className="mt-1 text-body-sm text-foreground">
                {mapping.disposition === "map" ? `Map to ${destination}` : dispositionLabel(mapping.disposition)}
              </p>
              <p className="mt-1 text-caption text-muted-foreground">
                {originLabel(mapping.origin)} · Review rank {formatReviewRank(mapping.rank_score)}
                {mapping.transform ? ` · Transform ${mapping.transform}` : ""}
              </p>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
