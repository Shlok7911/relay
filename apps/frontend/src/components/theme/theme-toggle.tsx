"use client";

import { Check, Monitor, Moon, Sun, type LucideIcon } from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { cn } from "@/lib/cn";
import { useTheme, type ThemeMode } from "@/components/theme/theme-provider";

const OPTIONS: Array<{ id: ThemeMode; label: string; icon: LucideIcon }> = [
  { id: "light", label: "Light", icon: Sun },
  { id: "dark", label: "Dark", icon: Moon },
  { id: "system", label: "System", icon: Monitor },
];

export function ThemeToggle() {
  const { mode, setMode } = useTheme();
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const menuId = useId();

  useEffect(() => {
    if (!open) return;
    const selected = OPTIONS.findIndex((option) => option.id === mode);
    itemRefs.current[selected]?.focus();

    function onPointer(event: PointerEvent) {
      if (!(event.target instanceof Node)) return;
      if (rootRef.current?.contains(event.target)) return;
      setOpen(false);
    }

    function onKey(event: globalThis.KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        buttonRef.current?.focus();
      }
    }

    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, mode]);

  function onMenuKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    const current = itemRefs.current.findIndex((node) => node === document.activeElement);
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const delta = event.key === "ArrowDown" ? 1 : -1;
      const next = (current + delta + OPTIONS.length) % OPTIONS.length;
      itemRefs.current[next]?.focus();
    } else if (event.key === "Home") {
      event.preventDefault();
      itemRefs.current[0]?.focus();
    } else if (event.key === "End") {
      event.preventDefault();
      itemRefs.current[OPTIONS.length - 1]?.focus();
    }
  }

  function choose(next: ThemeMode) {
    setMode(next);
    setOpen(false);
    buttonRef.current?.focus();
  }

  const current = OPTIONS.find((option) => option.id === mode);

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        className="inline-flex size-10 cursor-pointer items-center justify-center rounded-lg text-foreground transition-colors duration-fast ease-standard hover:bg-muted"
        aria-label={current ? `Theme: ${current.label}` : "Theme"}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        onClick={() => setOpen((value) => !value)}
      >
        <Sun className="size-5 dark:hidden" aria-hidden="true" />
        <Moon className="hidden size-5 dark:block" aria-hidden="true" />
      </button>
      {open ? (
        <div
          id={menuId}
          role="menu"
          aria-label="Theme"
          aria-orientation="vertical"
          className="absolute top-full right-0 z-popover mt-1 w-44 rounded-xl border border-popover-border bg-popover p-1 text-popover-foreground shadow-md"
          onKeyDown={onMenuKeyDown}
        >
          {OPTIONS.map((option, index) => {
            const Icon = option.icon;
            const selected = option.id === mode;
            return (
              <button
                key={option.id}
                ref={(node) => {
                  itemRefs.current[index] = node;
                }}
                type="button"
                role="menuitemradio"
                aria-checked={selected}
                className={cn(
                  "flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-2 text-left text-body-sm text-popover-foreground transition-colors duration-fast ease-standard hover:bg-muted",
                  selected && "bg-accent text-accent-foreground",
                )}
                onClick={() => choose(option.id)}
              >
                <Icon className="size-4 shrink-0" aria-hidden="true" />
                <span className="flex-1">{option.label}</span>
                {selected ? <Check className="size-4 shrink-0" aria-hidden="true" /> : null}
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}
