"use client";

import { useState } from "react";
import { entityLabel } from "@/lib/imports/format";
import type { CanonicalOption } from "@/lib/imports/mapping";

export function CanonicalFieldSelect({
  id,
  value,
  options,
  disabled,
  invalid,
  describedBy,
  onChange,
}: {
  id: string;
  value: string;
  options: CanonicalOption[];
  disabled: boolean;
  invalid: boolean;
  describedBy?: string;
  onChange: (field: string) => void;
}) {
  const [query, setQuery] = useState("");
  const needle = query.trim().toLowerCase();
  const filtered = needle
    ? options.filter((option) => `${entityLabel(option.field)} ${option.entity}.${option.field}`.toLowerCase().includes(needle))
    : options;
  const selected = options.find((option) => option.field === value);
  const visible =
    selected && !filtered.some((option) => option.field === selected.field) ? [selected, ...filtered] : filtered;
  const entity = options[0]?.entity ?? selected?.entity ?? "";

  return (
    <div className="flex flex-col gap-2">
      <label className="text-body-sm text-foreground" htmlFor={id}>
        Canonical field
      </label>
      {options.length > 8 ? (
        <input
          type="search"
          value={query}
          disabled={disabled}
          aria-label="Search canonical fields"
          placeholder="Search canonical fields"
          className="h-10 rounded-lg border border-input bg-surface px-3 text-body text-foreground placeholder:text-muted-foreground"
          onChange={(event) => setQuery(event.target.value)}
        />
      ) : null}
      <select
        id={id}
        value={value}
        disabled={disabled || options.length === 0}
        aria-invalid={invalid}
        aria-describedby={describedBy}
        className="h-10 rounded-lg border border-input bg-surface px-3 text-body text-foreground disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground"
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">Select a canonical field</option>
        {visible.map((option) => (
          <option key={option.field} value={option.field}>
            {entityLabel(option.field)} — {option.entity}.{option.field}
          </option>
        ))}
      </select>
      {selected && entity ? (
        <p className="text-body-sm text-foreground">
          Destination <span className="break-all text-mono">{entity}.{selected.field}</span>
        </p>
      ) : (
        <p className="text-body-sm text-muted-foreground">Choose the canonical field this column should fill.</p>
      )}
      {options.length === 0 ? (
        <p className="text-body-sm text-muted-foreground">No canonical field was suggested for this entity.</p>
      ) : null}
      {needle && filtered.length === 0 ? (
        <p className="text-body-sm text-muted-foreground">No canonical fields match that search.</p>
      ) : null}
    </div>
  );
}
