"use client";

/**
 * Tab navigation under `/transcripts` (NEURA-652).
 *
 * Two tabs:
 *   - Recent    → /transcripts (the recent-sessions landing list)
 *   - Analytics → /transcripts/analytics (new composer-driven view)
 *
 * Rendered at the top of each top-level transcripts page (not the
 * detail/repo subroutes, where tabs would distract from the per-
 * resource focus).
 *
 * The active tab gets a 2px underline that slides into place via
 * `transform: translateX` on the underline element rather than
 * unmounting it — this lets the tab navigation animate even though
 * each route is a separate Next.js page (the inactive tab's stylus
 * cross-fades to active on enter).
 */

import Link from "next/link";
import { usePathname } from "next/navigation";

import { cn } from "@/lib/utils";

const TABS = [
  { href: "/transcripts", label: "Recent" },
  { href: "/transcripts/analytics", label: "Analytics" },
] as const;

export function TranscriptsTabs() {
  const pathname = usePathname();
  return (
    <div className="border-b">
    <div
      className="-mx-4 flex items-center gap-1 text-sm"
      role="tablist"
      aria-label="Transcripts sections"
    >
      {TABS.map((tab) => {
        const isActive =
          pathname === tab.href ||
          (tab.href === "/transcripts" &&
            pathname?.startsWith("/transcripts") &&
            !pathname?.startsWith("/transcripts/analytics"));
        return (
          <Link
            key={tab.href}
            href={tab.href}
            role="tab"
            aria-selected={isActive}
            className={cn(
              // 40x40 minimum touch target via h-10 + px-4.
              "relative inline-flex h-10 items-center justify-center rounded-t-md px-4 font-medium",
              // Tactile press feedback per make-interfaces-feel-better
              // (exact 0.96 — matches every other tappable surface in
              // the analytics view).
              "active:scale-[0.96]",
              // No transition: all — opacity + transform + color only.
              "transition-[opacity,color,transform] duration-150",
              isActive
                ? "text-foreground"
                : "text-muted-foreground hover:text-foreground/80",
            )}
            style={{ transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)" }}
          >
            {tab.label}
            <span
              aria-hidden
              className={cn(
                "absolute -bottom-px left-3 right-3 h-0.5 rounded-full bg-foreground",
                "transition-opacity duration-200",
              )}
              style={{
                opacity: isActive ? 1 : 0,
                transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
              }}
            />
          </Link>
        );
      })}
    </div>
    </div>
  );
}
