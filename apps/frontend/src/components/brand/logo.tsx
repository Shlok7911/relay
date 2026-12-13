import { cn } from "@/lib/cn";

export function LogoMark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 32 32"
      className={cn("size-8 shrink-0", className)}
      aria-hidden="true"
    >
      <path
        d="M7 18.5h8.2c2.9 0 3.7-7.2 7.6-7.2"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.25"
        strokeLinecap="round"
      />
      <circle cx="7" cy="18.5" r="2.7" fill="currentColor" />
      <circle cx="22.8" cy="11.3" r="2.7" className="fill-sidebar-accent" />
    </svg>
  );
}
