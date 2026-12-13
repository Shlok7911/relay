"use client";

import { createContext, useContext, type ReactNode } from "react";
import type { ImportJob } from "@/lib/imports/types";

const ImportJobContext = createContext<ImportJob | null>(null);

export function ImportJobProvider({ job, children }: { job: ImportJob; children: ReactNode }) {
  return <ImportJobContext.Provider value={job}>{children}</ImportJobContext.Provider>;
}

export function useImportJob(): ImportJob {
  const job = useContext(ImportJobContext);
  if (!job) {
    throw new Error("Import job is unavailable.");
  }
  return job;
}
