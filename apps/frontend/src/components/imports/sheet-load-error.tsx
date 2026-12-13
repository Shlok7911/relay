"use client";

import { RetryButton } from "@/components/overview/retry-button";

export function SheetLoadError({ title = "Sheets could not be loaded", message }: { title?: string; message: string }) {
  return (
    <div role="alert" className="rounded-xl border border-card-border bg-card px-5 py-6 shadow-sm">
      <h2 className="text-h4 text-card-foreground">{title}</h2>
      <p className="mt-2 max-w-xl text-body text-muted-foreground">{message}</p>
      <div className="mt-4">
        <RetryButton />
      </div>
    </div>
  );
}