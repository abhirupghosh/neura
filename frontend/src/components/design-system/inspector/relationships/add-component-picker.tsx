/**
 * Searchable picker for adding a component to a section.
 *
 * Renders as a collapsible "+ Add component" trigger that expands into a
 * search input + grouped list. Clicking a row fires ``onPick(slug)`` —
 * the parent ``<SectionComponentsList>`` is the one that actually issues
 * the POST.
 *
 * Why not a popover/dropdown? On narrow Inspector columns (~320px) a
 * popover would clip; the inline disclosure pattern keeps everything in
 * the right-rail flow.
 */
"use client";

import { ChevronDown, Plus, Search } from "lucide-react";
import { useMemo, useState } from "react";

import { Input } from "@/components/ui/input";
import { useComponents } from "@/lib/design-system/hooks";
import type { DSComponent } from "@/lib/design-system/types";

interface AddComponentPickerProps {
  onPick: (componentSlug: string) => Promise<void> | void;
  /**
   * Optional list of slugs that are already in the parent (so the picker
   * can grey them out). The picker still allows duplicates — the backend
   * is the source of truth on whether multiple of the same component are
   * allowed in one section.
   */
  excludeSlugs?: ReadonlyArray<string>;
}

export function AddComponentPicker({
  onPick,
  excludeSlugs,
}: AddComponentPickerProps) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const { data, isLoading, error } = useComponents();

  const filtered = useMemo<DSComponent[]>(() => {
    const list = data ?? [];
    const q = search.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (c) =>
        c.slug.toLowerCase().includes(q) ||
        c.name.toLowerCase().includes(q) ||
        (c.category ?? "").toLowerCase().includes(q),
    );
  }, [data, search]);

  // Group by category for scannability.
  const grouped = useMemo<Record<string, DSComponent[]>>(() => {
    const out: Record<string, DSComponent[]> = {};
    for (const c of filtered) {
      const key = c.category ?? "uncategorised";
      (out[key] ??= []).push(c);
    }
    return out;
  }, [filtered]);

  const groupKeys = Object.keys(grouped).sort();
  const excluded = new Set(excludeSlugs ?? []);

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        data-testid="add-component-trigger"
        // Phase 17 / NEURA-530: ``min-h-11`` on phone for the 44px tap floor.
        className="inline-flex min-h-11 items-center gap-1 self-start rounded-md border bg-background px-3 py-1.5 text-[13px] hover:bg-muted/40 sm:min-h-0 sm:text-[12px]"
      >
        <Plus className="h-3.5 w-3.5" />
        Add component
      </button>
    );
  }

  return (
    <div
      className="flex flex-col gap-2 rounded-md border bg-background p-3"
      data-testid="add-component-picker"
    >
      <div className="flex items-center gap-2">
        <Search className="h-3.5 w-3.5 text-muted-foreground" />
        <Input
          autoFocus
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search components by slug, name, category…"
          // Phase 17: ``h-11`` on phone so the search field is tappable
          // and avoids iOS zoom-on-focus (font-size >= 16px).
          className="h-11 flex-1 text-base sm:h-7 sm:text-[12px]"
          data-testid="add-component-search"
        />
        <button
          type="button"
          aria-label="Close picker"
          onClick={() => {
            setOpen(false);
            setSearch("");
          }}
          // Phase 17: ``min-h-11 min-w-11`` on phone.
          className="flex min-h-11 min-w-11 items-center justify-center rounded p-1 text-muted-foreground hover:bg-muted/40 hover:text-foreground sm:min-h-0 sm:min-w-0"
        >
          <ChevronDown className="h-4 w-4 sm:h-3.5 sm:w-3.5" />
        </button>
      </div>

      {error ? (
        <p className="text-xs text-destructive">
          Couldn&apos;t load components: {(error as Error).message}
        </p>
      ) : isLoading ? (
        <p className="text-xs text-muted-foreground">Loading components…</p>
      ) : groupKeys.length === 0 ? (
        <p className="text-xs text-muted-foreground italic">No matches.</p>
      ) : (
        <ul
          className="flex max-h-72 flex-col gap-2 overflow-y-auto"
          data-testid="add-component-results"
        >
          {groupKeys.map((cat) => (
            <li key={cat} className="flex flex-col gap-1">
              <h4 className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                {cat}
              </h4>
              <ul className="flex flex-col">
                {grouped[cat].map((c) => {
                  const isExcluded = excluded.has(c.slug);
                  return (
                    <li key={c.id}>
                      <button
                        type="button"
                        disabled={isExcluded}
                        onClick={async () => {
                          await onPick(c.slug);
                          setOpen(false);
                          setSearch("");
                        }}
                        data-testid={`add-component-pick-${c.slug}`}
                        // Phase 17: ``min-h-11`` on phone so each row clears
                        // the iOS 44px tap-target floor.
                        className="flex min-h-11 w-full items-center justify-between gap-2 rounded px-2 py-2 text-left text-[13px] hover:bg-muted/40 disabled:cursor-not-allowed disabled:opacity-40 sm:min-h-0 sm:py-1 sm:text-[12px]"
                      >
                        <span className="truncate font-medium">{c.name}</span>
                        <span className="truncate font-mono text-[11px] text-muted-foreground">
                          {c.slug}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
