"use client";

import { Building2, ChevronDown, PanelLeftClose, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import { LogoMark } from "@/components/brand/logo";
import { NAV_ITEMS } from "@/components/shell/nav-items";
import { useShell } from "@/components/shell/shell-provider";
import { cn } from "@/lib/cn";
import { ACTIVE_WORKSPACE_NAME } from "@/lib/workspace";

export function Sidebar() {
  const pathname = usePathname();
  const { closeMobile, mobileOpen, sidebarExpanded, toggleSidebar } = useShell();
  const [workspaceOpen, setWorkspaceOpen] = useState(false);
  const workspaceRef = useRef<HTMLDivElement>(null);
  const workspacePanelId = useId();

  useEffect(() => {
    if (!workspaceOpen) return;

    function onPointer(event: PointerEvent) {
      if (!(event.target instanceof Node)) return;
      if (workspaceRef.current?.contains(event.target)) return;
      setWorkspaceOpen(false);
    }

    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") setWorkspaceOpen(false);
    }

    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [workspaceOpen]);

  return (
    <>
      <aside
        id="app-sidebar"
        className="sidebar-frame"
        aria-label="Sidebar"
        {...(mobileOpen ? { role: "dialog" as const, "aria-modal": true as const } : {})}
      >
        <div className="sidebar-brand flex h-header items-center gap-2 px-3">
          {sidebarExpanded ? (
            <LogoMark />
          ) : (
            <button
              type="button"
              className="sidebar-logo relative inline-flex size-10 shrink-0 cursor-pointer items-center justify-center rounded-lg text-sidebar-foreground transition-colors duration-fast ease-standard hover:bg-sidebar-hover"
              aria-label="Expand sidebar"
              aria-controls="app-sidebar"
              aria-expanded={false}
              onClick={() => {
                setWorkspaceOpen(false);
                toggleSidebar();
              }}
            >
              <LogoMark />
              <span className="sidebar-tooltip" aria-hidden="true">
                Expand sidebar
              </span>
            </button>
          )}
          <span className="sidebar-label min-w-0 flex-1 truncate text-h4 text-sidebar-foreground">
            Relay
          </span>
          <button
            type="button"
            className="inline-flex size-10 shrink-0 cursor-pointer items-center justify-center rounded-lg text-sidebar-foreground transition-colors duration-fast ease-standard hover:bg-sidebar-hover lg:hidden"
            aria-label="Close navigation"
            onClick={() => closeMobile("menu")}
          >
            <X className="size-5" aria-hidden="true" />
          </button>
          <button
            type="button"
            className="sidebar-collapse ml-auto hidden size-10 shrink-0 cursor-pointer items-center justify-center rounded-lg text-sidebar-foreground transition-colors duration-fast ease-standard hover:bg-sidebar-hover lg:inline-flex"
            aria-label="Collapse sidebar"
            aria-expanded={true}
            aria-controls="app-sidebar"
            onClick={() => {
              setWorkspaceOpen(false);
              toggleSidebar();
            }}
          >
            <PanelLeftClose className="size-5" aria-hidden="true" />
          </button>
        </div>

        <div className="px-3 pb-2">
          <div ref={workspaceRef} className="relative">
            <button
              type="button"
              className="sidebar-workspace relative flex h-10 w-full cursor-pointer items-center gap-3 rounded-lg px-3 text-sidebar-foreground transition-colors duration-fast ease-standard hover:bg-sidebar-hover"
              aria-label={`Workspace, ${ACTIVE_WORKSPACE_NAME}`}
              aria-expanded={workspaceOpen}
              aria-controls={workspacePanelId}
              onClick={() => setWorkspaceOpen((open) => !open)}
            >
              <Building2 className="size-5 shrink-0" aria-hidden="true" />
              <span className="sidebar-label min-w-0 flex-1 truncate text-left text-body">
                {ACTIVE_WORKSPACE_NAME}
              </span>
              <ChevronDown className="sidebar-label size-4 shrink-0 text-sidebar-muted" aria-hidden="true" />
              <span className="sidebar-tooltip" aria-hidden="true">
                {ACTIVE_WORKSPACE_NAME}
              </span>
            </button>
            {workspaceOpen ? (
              <div
                id={workspacePanelId}
                role="dialog"
                aria-label="Workspace"
                className="workspace-popover rounded-xl border border-popover-border bg-popover p-3 text-popover-foreground shadow-md"
              >
                <p className="text-label text-muted-foreground uppercase">Workspace</p>
                <p className="mt-2 text-body text-popover-foreground">{ACTIVE_WORKSPACE_NAME}</p>
                <p className="mt-1 text-caption text-muted-foreground">Current workspace</p>
              </div>
            ) : null}
          </div>
        </div>

        <nav className="sidebar-nav flex flex-1 flex-col px-3 pb-4" aria-label="Primary">
          <p className="sidebar-label px-3 pb-2 text-label text-sidebar-section-label uppercase">
            Navigation
          </p>
          <ul className="flex flex-col gap-1">
            {NAV_ITEMS.map((item) => {
              const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
              const Icon = item.icon;
              return (
                <li key={item.href}>
                  <Link
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    aria-label={item.soon ? `${item.label}, coming soon` : item.label}
                    className={cn(
                      "nav-item relative flex h-10 items-center gap-3 rounded-lg px-3 no-underline transition-colors duration-fast ease-standard",
                      active
                        ? "bg-sidebar-active text-sidebar-active-foreground"
                        : "text-sidebar-foreground hover:bg-sidebar-hover",
                    )}
                    onClick={() => {
                      setWorkspaceOpen(false);
                      closeMobile("main");
                    }}
                  >
                    <span
                      aria-hidden="true"
                      className={cn(
                        "absolute top-1/2 left-0 h-5 w-0.5 -translate-y-1/2 rounded-full bg-sidebar-active-border",
                        active ? "opacity-100" : "opacity-0",
                      )}
                    />
                    <Icon
                      className={cn(
                        "size-5 shrink-0",
                        active ? "text-sidebar-active-foreground" : "text-sidebar-foreground",
                      )}
                      aria-hidden="true"
                    />
                    <span
                      className={cn(
                        "sidebar-label min-w-0 flex-1 truncate text-body",
                        active ? "text-sidebar-active-foreground" : "text-sidebar-foreground",
                      )}
                    >
                      {item.label}
                    </span>
                    {item.soon ? (
                      <span className="sidebar-label rounded-md bg-sidebar-badge px-1.5 py-0.5 text-caption text-sidebar-badge-foreground">
                        Soon
                      </span>
                    ) : null}
                    <span className="sidebar-tooltip" aria-hidden="true">
                      {item.soon ? `${item.label} (coming soon)` : item.label}
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
        </nav>
      </aside>
      <button
        type="button"
        className="sidebar-overlay"
        aria-label="Close navigation"
        tabIndex={-1}
        onClick={() => closeMobile("menu")}
      />
    </>
  );
}
