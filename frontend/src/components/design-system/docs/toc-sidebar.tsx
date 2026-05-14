"use client";

/**
 * Left-rail TOC for the Docs lens.
 *
 * - 14 entries (one per top-level schema table).
 * - Each row carries a live row count badge fetched once via `useHealth`.
 * - Active section is driven by an IntersectionObserver registered by
 *   the parent page — we just consume the active anchor as a prop.
 * - Mobile (<md) collapses to a native `<select>` for navigation; we
 *   keep that lightweight rather than re-implementing a sheet picker.
 * - `j` / `k` keyboard handlers move the visual cursor (which then
 *   scrolls the matching section). `g s` focuses the toolbar's search
 *   input — that's owned by the page header and we just look it up via
 *   document.getElementById to avoid prop-drilling.
 */

import * as React from "react";
import { cn } from "@/lib/utils";

import {
  ENTITY_DISPLAY,
  ENTITY_HEALTH_KEY,
  type EntityKey,
  getAnchorId,
} from "./entity-map";

export interface TocEntry {
  sectionNumber: string;
  tableName: EntityKey;
  display: string;
  anchorId: string;
}

interface TocSidebarProps {
  entries: TocEntry[];
  /** Row counts keyed by health-report key. */
  rowCounts: Record<string, number> | undefined;
  /** Currently visible section's anchor id. */
  activeAnchor: string | null;
  /** Notified when the user clicks a TOC entry. */
  onJump: (anchorId: string) => void;
}

export function TocSidebar({
  entries,
  rowCounts,
  activeAnchor,
  onJump,
}: TocSidebarProps) {
  // Track the focused entry index for keyboard navigation. The visible
  // focus index is *derived* from either the user's last manual
  // keypress or — when there's no manual override — from the
  // currently-active anchor. As the user scrolls and `activeAnchor`
  // moves, the manual override naturally falls behind, so we treat any
  // value equal to `derivedFromAnchor` as "release the override".
  const [manualFocus, setManualFocus] = React.useState<number | null>(null);

  const derivedFromAnchor = React.useMemo(() => {
    if (!activeAnchor) return 0;
    const idx = entries.findIndex((e) => e.anchorId === activeAnchor);
    return idx >= 0 ? idx : 0;
  }, [activeAnchor, entries]);

  // If the override matches what the scroll position would have
  // produced, prefer the derived value so it stays live as the user
  // continues scrolling. This avoids ever syncing state from an effect.
  const focusIndex =
    manualFocus !== null && manualFocus !== derivedFromAnchor
      ? manualFocus
      : derivedFromAnchor;

  const setFocusIndex = React.useCallback(
    (updater: number | ((prev: number) => number)) => {
      setManualFocus((prev) => {
        const current = prev ?? derivedFromAnchor;
        return typeof updater === "function" ? updater(current) : updater;
      });
    },
    [derivedFromAnchor],
  );

  React.useEffect(() => {
    function onKey(e: KeyboardEvent) {
      // Ignore when the user is typing in an input/textarea/contenteditable.
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (e.key === "j") {
        e.preventDefault();
        setFocusIndex((i) => {
          const next = Math.min(entries.length - 1, i + 1);
          onJump(entries[next].anchorId);
          return next;
        });
      } else if (e.key === "k") {
        e.preventDefault();
        setFocusIndex((i) => {
          const next = Math.max(0, i - 1);
          onJump(entries[next].anchorId);
          return next;
        });
      } else if (e.key === "g") {
        // Two-key chord: `g s` focuses the toolbar search input.
        const onSecond = (ev: KeyboardEvent) => {
          window.removeEventListener("keydown", onSecond);
          if (ev.key === "s") {
            ev.preventDefault();
            const search = document.getElementById(
              "docs-section-search",
            ) as HTMLInputElement | null;
            search?.focus();
          }
        };
        window.addEventListener("keydown", onSecond);
        // Drop the chord listener if a second key didn't come within 800ms.
        window.setTimeout(
          () => window.removeEventListener("keydown", onSecond),
          800,
        );
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [entries, onJump, setFocusIndex]);

  return (
    <>
      {/* Desktop sidebar (>= md) */}
      <aside
        aria-label="Schema doc sections"
        data-testid="docs-toc"
        className={cn(
          "hidden md:sticky md:top-0 md:flex",
          "h-[calc(100vh-57px)] w-[260px] shrink-0 flex-col border-r bg-background/60",
        )}
      >
        <div className="border-b px-4 py-3">
          <h2 className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
            Schema
          </h2>
          <p className="mt-1 text-sm font-medium text-foreground">
            14 tables
          </p>
        </div>

        <nav className="min-h-0 flex-1 overflow-y-auto px-2 py-3">
          <ul className="flex flex-col gap-0.5">
            {entries.map((entry, idx) => {
              const active = entry.anchorId === activeAnchor;
              const focused = idx === focusIndex;
              const count = rowCounts?.[ENTITY_HEALTH_KEY[entry.tableName]];
              return (
                <li key={entry.anchorId}>
                  <a
                    href={`#${entry.anchorId}`}
                    data-testid={`toc-link-${entry.tableName}`}
                    data-active={active ? "true" : undefined}
                    onClick={(e) => {
                      e.preventDefault();
                      setFocusIndex(idx);
                      onJump(entry.anchorId);
                    }}
                    className={cn(
                      "group flex items-center gap-2 rounded-md px-2.5 py-1.5 text-sm transition-colors",
                      active
                        ? "bg-primary/10 font-medium text-foreground"
                        : focused
                          ? "bg-muted/60 text-foreground"
                          : "text-muted-foreground hover:bg-muted/50 hover:text-foreground",
                    )}
                  >
                    <span
                      className={cn(
                        "w-5 shrink-0 text-right font-mono text-[10.5px]",
                        active
                          ? "text-primary"
                          : "text-muted-foreground/70",
                      )}
                    >
                      {entry.sectionNumber}
                    </span>
                    <span className="flex-1 truncate">{entry.display}</span>
                    {typeof count === "number" ? (
                      <span
                        className={cn(
                          "rounded-full px-1.5 py-0.5 text-[10px] font-medium tabular-nums",
                          count > 0
                            ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                            : "bg-muted text-muted-foreground/80",
                        )}
                      >
                        {count}
                      </span>
                    ) : null}
                  </a>
                </li>
              );
            })}
          </ul>
        </nav>

        <div className="border-t px-4 py-3 text-[11px] leading-snug text-muted-foreground">
          <kbd className="rounded border bg-muted px-1 font-mono">j</kbd>
          <kbd className="ml-1 rounded border bg-muted px-1 font-mono">k</kbd>{" "}
          move &middot;{" "}
          <kbd className="rounded border bg-muted px-1 font-mono">g s</kbd> search
        </div>
      </aside>

      {/* Mobile dropdown (<md) */}
      <div className="border-b bg-background px-4 py-2 md:hidden">
        <label htmlFor="docs-toc-mobile" className="sr-only">
          Jump to section
        </label>
        <select
          id="docs-toc-mobile"
          value={activeAnchor ?? entries[0]?.anchorId ?? ""}
          onChange={(e) => onJump(e.target.value)}
          className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring"
        >
          {entries.map((entry) => {
            const count = rowCounts?.[ENTITY_HEALTH_KEY[entry.tableName]];
            return (
              <option key={entry.anchorId} value={entry.anchorId}>
                {entry.sectionNumber}. {entry.display}
                {typeof count === "number" ? ` (${count})` : ""}
              </option>
            );
          })}
        </select>
      </div>
    </>
  );
}

/**
 * Helper to derive the ordered TOC list from `schema-docs.json`.
 * We sort by section number (parsed as a tuple) so `5` < `5.1` < `15`.
 */
export function buildTocEntries(
  tables: Record<string, { table_name: string; section_number: string }>,
): TocEntry[] {
  const entries: TocEntry[] = Object.values(tables)
    .filter((t) => t.table_name in ENTITY_DISPLAY)
    .map((t) => ({
      sectionNumber: t.section_number,
      tableName: t.table_name as EntityKey,
      display: ENTITY_DISPLAY[t.table_name as EntityKey],
      anchorId: getAnchorId(t.table_name),
    }));

  entries.sort((a, b) => {
    const ap = a.sectionNumber.split(".").map(Number);
    const bp = b.sectionNumber.split(".").map(Number);
    for (let i = 0; i < Math.max(ap.length, bp.length); i++) {
      const av = ap[i] ?? 0;
      const bv = bp[i] ?? 0;
      if (av !== bv) return av - bv;
    }
    return 0;
  });

  return entries;
}
