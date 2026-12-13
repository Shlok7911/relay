"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
  type RefObject,
} from "react";
import { usePathname } from "next/navigation";

const COLLAPSED_KEY = "relay-sidebar-collapsed";
const SIDEBAR_EVENT = "relay-sidebar-change";

type ShellContextValue = {
  mobileOpen: boolean;
  openMobile: () => void;
  closeMobile: (focus?: "menu" | "main") => void;
  sidebarExpanded: boolean;
  toggleSidebar: () => void;
  menuButtonRef: RefObject<HTMLButtonElement | null>;
};

const ShellContext = createContext<ShellContextValue | null>(null);

function subscribeSidebar(onStoreChange: () => void) {
  const onChange = () => onStoreChange();
  window.addEventListener(SIDEBAR_EVENT, onChange);
  return () => window.removeEventListener(SIDEBAR_EVENT, onChange);
}

function sidebarSnapshot() {
  return document.documentElement.dataset.sidebar === "collapsed" ? "collapsed" : "expanded";
}

function sidebarServerSnapshot() {
  return "expanded";
}

function focusables(container: HTMLElement) {
  return Array.from(
    container.querySelectorAll<HTMLElement>("a[href], button:not([disabled])"),
  ).filter((element) => element.getClientRects().length > 0);
}

export function ShellProvider({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);
  const sidebarState = useSyncExternalStore(
    subscribeSidebar,
    sidebarSnapshot,
    sidebarServerSnapshot,
  );
  const sidebarExpanded = sidebarState === "expanded";
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const mobileOpenRef = useRef(false);

  useEffect(() => {
    mobileOpenRef.current = mobileOpen;
    document.documentElement.dataset.mobileNav = mobileOpen ? "open" : "closed";
  }, [mobileOpen]);

  useEffect(() => {
    const media = window.matchMedia("(min-width: 64rem)");
    const onChange = () => {
      if (media.matches) setMobileOpen(false);
    };
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    if (!mobileOpenRef.current) return;
    setMobileOpen(false);
    const frame = window.requestAnimationFrame(() => {
      document.getElementById("main")?.focus();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [pathname]);

  useEffect(() => {
    if (!mobileOpen) return;
    const sidebar = document.getElementById("app-sidebar");
    if (!sidebar) return;

    const frame = window.requestAnimationFrame(() => {
      focusables(sidebar)[0]?.focus();
    });

    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        setMobileOpen(false);
        window.requestAnimationFrame(() => menuButtonRef.current?.focus());
        return;
      }
      if (event.key !== "Tab" || !sidebar) return;
      const items = focusables(sidebar);
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener("keydown", onKey);
    return () => {
      window.cancelAnimationFrame(frame);
      document.removeEventListener("keydown", onKey);
    };
  }, [mobileOpen]);

  const openMobile = useCallback(() => setMobileOpen(true), []);

  const closeMobile = useCallback((focus?: "menu" | "main") => {
    setMobileOpen(false);
    if (!focus) return;
    window.requestAnimationFrame(() => {
      if (focus === "main") document.getElementById("main")?.focus();
      else menuButtonRef.current?.focus();
    });
  }, []);

  const toggleSidebar = useCallback(() => {
    const next = document.documentElement.dataset.sidebar === "collapsed" ? "expanded" : "collapsed";
    document.documentElement.dataset.sidebar = next;
    try {
      localStorage.setItem(COLLAPSED_KEY, next === "collapsed" ? "1" : "0");
    } catch {
      /* The width still updates for this visit. */
    }
    window.dispatchEvent(new Event(SIDEBAR_EVENT));
  }, []);

  return (
    <ShellContext.Provider
      value={{
        mobileOpen,
        openMobile,
        closeMobile,
        sidebarExpanded,
        toggleSidebar,
        menuButtonRef,
      }}
    >
      {children}
    </ShellContext.Provider>
  );
}

export function useShell() {
  const context = useContext(ShellContext);
  if (!context) {
    throw new Error("useShell must be used within ShellProvider");
  }
  return context;
}
