"use client";

import { JobUnavailable } from "@/components/imports/job-unavailable";

export default function ImportJobError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <JobUnavailable
      title="This import could not be loaded"
      message="Something went wrong while loading this import."
      onRetry={reset}
    />
  );
}
