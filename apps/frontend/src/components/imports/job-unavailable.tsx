"use client";

import Link from "next/link";
import { importsPageClass } from "@/components/imports/imports-layout";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { RetryButton } from "@/components/overview/retry-button";

export function JobUnavailable({
  title,
  message,
  notFound = false,
  onRetry,
}: {
  title: string;
  message: string;
  notFound?: boolean;
  onRetry?: () => void;
}) {
  return (
    <div className={importsPageClass}>
      <div role="alert" className="rounded-xl border border-card-border bg-card px-6 py-8 shadow-sm">
        <h1 className="text-h3 text-card-foreground">{title}</h1>
        <p className="mt-2 max-w-xl text-body text-muted-foreground">{message}</p>
        <div className="mt-5 flex flex-wrap items-center gap-3">
          {notFound ? null : <RetryButton onRetry={onRetry} />}
          <Link href="/imports" className={notFound ? primaryActionClass : "text-body-sm text-link no-underline hover:underline"}>
            Back to imports
          </Link>
        </div>
      </div>
    </div>
  );
}
