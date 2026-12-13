"use client";

import { Menu, UserRound } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { titleForPath } from "@/components/shell/nav-items";
import { useShell } from "@/components/shell/shell-provider";
import { ThemeToggle } from "@/components/theme/theme-toggle";

export function Header() {
  const pathname = usePathname();
  const { mobileOpen, openMobile, menuButtonRef } = useShell();
  const title = titleForPath(pathname);

  return (
    <header className="sticky top-0 z-header flex h-header min-w-0 items-center gap-3 border-b border-border bg-surface px-4 lg:px-6">
      <button
        ref={menuButtonRef}
        type="button"
        className="inline-flex size-10 shrink-0 cursor-pointer items-center justify-center rounded-lg text-foreground transition-colors duration-fast ease-standard hover:bg-muted lg:hidden"
        aria-label="Open navigation"
        aria-controls="app-sidebar"
        aria-expanded={mobileOpen}
        onClick={openMobile}
      >
        <Menu className="size-5" aria-hidden="true" />
      </button>
      <nav aria-label="Breadcrumb" className="min-w-0 flex-1">
        <ol className="flex min-w-0 items-center gap-2">
          <li className="hidden sm:list-item">
            <Link
              href="/overview"
              className="text-body-sm text-muted-foreground no-underline transition-colors duration-fast ease-standard hover:text-foreground"
            >
              Relay
            </Link>
          </li>
          <li className="hidden text-muted-foreground sm:list-item" aria-hidden="true">
            /
          </li>
          <li className="truncate text-body text-foreground" aria-current="page">
            {title}
          </li>
        </ol>
      </nav>
      <div className="flex shrink-0 items-center gap-2">
        <ThemeToggle />
        <div className="flex items-center gap-2" role="group" aria-label="Account placeholder">
          <span
            className="flex size-8 items-center justify-center rounded-3xl bg-accent text-accent-foreground"
            aria-hidden="true"
          >
            <UserRound className="size-4" />
          </span>
          <span className="hidden text-body-sm text-foreground sm:inline">Account</span>
        </div>
      </div>
    </header>
  );
}
