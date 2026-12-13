"use client";

import { TriangleAlert } from "lucide-react";
import { overviewPageClass } from "@/components/overview/overview-layout";
import { RetryButton } from "@/components/overview/retry-button";

export function OverviewErrorPanel({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className={overviewPageClass}>
      <header className="flex max-w-2xl flex-col gap-2">
        <h1 className="text-h1 text-foreground">Overview</h1>
        <p className="text-body-lg text-muted-foreground">Your workspace at a glance.</p>
      </header>
      <div role="alert" className="rounded-xl border border-card-border bg-card px-6 py-8 shadow-sm">
        <span className="flex size-10 items-center justify-center rounded-lg bg-danger-background text-danger">
          <TriangleAlert className="size-5" aria-hidden="true" />
        </span>
        <h2 className="mt-4 text-h4 text-card-foreground">This page could not be loaded.</h2>
        <p className="mt-2 max-w-xl text-body text-muted-foreground">{message}</p>
        <div className="mt-5">
          <RetryButton onRetry={onRetry} />
        </div>
      </div>
    </div>
  );
}
