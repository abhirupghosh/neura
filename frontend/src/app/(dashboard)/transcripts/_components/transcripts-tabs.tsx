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
    <div
      className="flex items-center gap-2"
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
              "inline-flex h-11 items-center justify-center rounded-md border border-foreground/70 px-4 text-base font-medium md:h-10 md:text-sm",
              "active:scale-[0.96] transition-ink-fade duration-150 ease-press",
              isActive
                ? "bg-foreground text-background"
                : "bg-background text-foreground hover:bg-accent",
            )}
          >
            {tab.label}
          </Link>
        );
      })}
    </div>
  );
}
