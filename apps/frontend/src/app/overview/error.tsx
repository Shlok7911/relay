"use client";

import { OverviewErrorPanel } from "@/components/overview/overview-error-panel";

export default function OverviewError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <OverviewErrorPanel
      message="Something went wrong while loading this page."
      onRetry={reset}
    />
  );
}
