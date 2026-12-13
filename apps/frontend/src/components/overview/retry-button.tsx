"use client";

import { useRouter } from "next/navigation";
import { primaryActionClass } from "@/components/overview/overview-layout";

export function RetryButton({ onRetry }: { onRetry?: () => void }) {
  const router = useRouter();

  return (
    <button
      type="button"
      className={primaryActionClass}
      onClick={() => {
        if (onRetry) onRetry();
        else router.refresh();
      }}
    >
      Try again
    </button>
  );
}
