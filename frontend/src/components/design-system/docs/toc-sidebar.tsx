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
  ENTITY_HEALTH_KEY,
} from "./entity-map";
import type { TocEntry } from "./toc-entries";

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

  // Hold the latest reactive values in a ref so the keydown listener is
  // registered only once (on mount) and always sees up-to-date values
  // without being torn-down and re-attached on every render.
  const handlerRef = React.useRef<{
    entries: TocEntry[];
    onJump: (anchorId: string) => void;
    setFocusIndex: (updater: number | ((prev: number) => number)) => void;
  }>({ entries, onJump, setFocusIndex });
  React.useEffect(() => {
    handlerRef.current = { entries, onJump, setFocusIndex };
  });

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
      const { entries: es, onJump: jump, setFocusIndex: setIdx } = handlerRef.current;
      if (e.key === "j") {
        e.preventDefault();
        setIdx((i) => {
          const next = Math.min(es.length - 1, i + 1);
          jump(es[next].anchorId);
          return next;
        });
      } else if (e.key === "k") {
        e.preventDefault();
        setIdx((i) => {
          const next = Math.max(0, i - 1);
          jump(es[next].anchorId);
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
  }, []);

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
              // Prevent the native hash jump so it doesn't fight the smooth
              // scroll in onJump (which uses history.replaceState to update
              // the hash without a re-jump or history entry).
              function handleClick(e: React.MouseEvent<HTMLAnchorElement>) {
                e.preventDefault();
                setFocusIndex(idx);
                onJump(entry.anchorId);
              }
              return (
                <li key={entry.anchorId}>
                  <a
                    href={`#${entry.anchorId}`}
                    data-testid={`toc-link-${entry.tableName}`}
                    data-active={active ? "true" : undefined}
                    onClick={handleClick}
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
                            ? "bg-surface-success text-surface-success-foreground"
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

      {/* Mobile chip-select (<md) — sticky horizontal scroller. Each chip
          reveals one section; tapping it triggers the same `onJump`
          smooth-scroll the desktop sidebar uses. The active chip
          auto-scrolls itself into view so the user never loses sight of
          where they are in the table-of-contents while reading. */}
      <MobileTocChipBar
        entries={entries}
        rowCounts={rowCounts}
        activeAnchor={activeAnchor}
        onJump={onJump}
      />
    </>
  );
}

interface MobileTocChipBarProps {
  entries: TocEntry[];
  rowCounts: Record<string, number> | undefined;
  activeAnchor: string | null;
  onJump: (anchorId: string) => void;
}

function MobileTocChipBar({
  entries,
  rowCounts,
  activeAnchor,
  onJump,
}: MobileTocChipBarProps) {
  const containerRef = React.useRef<HTMLDivElement | null>(null);

  // Keep the active chip visible as the user scroll-spies through
  // sections. We use `scrollIntoView({ inline: "center" })` rather than
  // mutating `scrollLeft` directly so the browser respects user-defined
  // smooth-scroll preferences (`prefers-reduced-motion`).
  React.useEffect(() => {
    if (!activeAnchor || !containerRef.current) return;
    const el = containerRef.current.querySelector<HTMLElement>(
      `[data-anchor="${activeAnchor}"]`,
    );
    if (!el) return;
    el.scrollIntoView({
      behavior: "smooth",
      inline: "center",
      block: "nearest",
    });
  }, [activeAnchor]);

  return (
    <nav
      aria-label="Schema doc sections (mobile)"
      data-testid="docs-toc-mobile"
      ref={containerRef}
      className={cn(
        "sticky top-0 z-10 flex shrink-0 items-center gap-1.5 border-b bg-background/95 px-3 py-2 backdrop-blur md:hidden",
        "overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden",
      )}
    >
      {entries.map((entry) => {
        const count = rowCounts?.[ENTITY_HEALTH_KEY[entry.tableName]];
        const active = entry.anchorId === activeAnchor;
        return (
          <button
            key={entry.anchorId}
            type="button"
            data-anchor={entry.anchorId}
            data-testid={`toc-chip-${entry.tableName}`}
            aria-current={active ? "true" : undefined}
            onClick={() => onJump(entry.anchorId)}
            className={cn(
              // ≥36px tap height.
              "inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors",
              active
                ? "border-foreground bg-foreground text-background"
                : "border-input bg-background text-muted-foreground hover:bg-accent hover:text-foreground",
            )}
          >
            <span className="font-mono text-[10px] opacity-70">
              {entry.sectionNumber}
            </span>
            <span>{entry.display}</span>
            {typeof count === "number" ? (
              <span
                className={cn(
                  "rounded-full px-1.5 py-0.5 text-[10px] tabular-nums",
                  active
                    ? "bg-background/20 text-background"
                    : "bg-muted text-muted-foreground",
                )}
              >
                {count}
              </span>
            ) : null}
          </button>
        );
      })}
    </nav>
  );
}
