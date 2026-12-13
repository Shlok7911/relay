"use client";

import type { ReactNode } from "react";
import { Header } from "@/components/shell/header";
import { ShellProvider } from "@/components/shell/shell-provider";
import { Sidebar } from "@/components/shell/sidebar";
import { ThemeProvider } from "@/components/theme/theme-provider";

export function AppShell({ children }: { children: ReactNode }) {
  return (
    <ThemeProvider>
      <ShellProvider>
        <div className="flex min-h-dvh bg-background text-foreground">
          <a className="skip-link" href="#main">
            Skip to content
          </a>
          <Sidebar />
          <div className="flex min-w-0 flex-1 flex-col">
            <Header />
            <main id="main" tabIndex={-1} className="flex-1 px-4 py-6 outline-none lg:px-8 lg:py-8">
              {children}
            </main>
          </div>
        </div>
      </ShellProvider>
    </ThemeProvider>
  );
}
