"use client";

/**
 * Lens 1 — Catalog
 *
 * Top-level orchestrator for the catalog route. Owns its own search /
 * filter / sort state (the shell topbar inputs are not wired to a shared
 * context yet, see neura-for-design foundation). Mounts:
 *
 *   <FilterRail /> ← faceted checkboxes, counts, clear-all
 *   <ComponentGrid /> ← cards, loading skeleton, empty + error states
 *
 * Keyboard: `/` focuses the in-lens search input.
 */

import { useDeferredValue, useEffect, useMemo, useRef } from "react";
import { Search } from "lucide-react";

import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useComponents } from "@/lib/design-system/hooks";

import { CreateComponentButton } from "@/components/design-system/create-component/create-component-button";
import { ComponentGrid } from "./component-grid";
import { FilterChipBar, FilterRail } from "./filter-rail";
import {
  applyFilters,
  useCatalogState,
  useFacetCounts,
  type SortKey,
} from "./use-catalog-state";

const SORT_OPTIONS: { value: SortKey; label: string }[] = [
  { value: "recently_updated", label: "Recently updated" },
  { value: "name_asc", label: "Name A→Z" },
  { value: "status_draft_first", label: "Status (draft first)" },
  { value: "most_used", label: "Most used" },
];

export function CatalogLens() {
  const { data, error, isLoading } = useComponents();
  const { state, dispatch, isFiltered } = useCatalogState();

  // Defer the search value so typing doesn't block render. Combined with
  // SWR's keepPreviousData, the grid never flashes a spinner mid-typing.
  const deferredSearch = useDeferredValue(state.search);
  const effectiveState = useMemo(
    () => ({ ...state, search: deferredSearch }),
    [state, deferredSearch],
  );

  const filtered = useMemo(
    () => applyFilters(data, effectiveState),
    [data, effectiveState],
  );
  const facetCounts = useFacetCounts(data, effectiveState);

  const searchRef = useRef<HTMLInputElement | null>(null);

  // `/` focuses the search input — only when nothing else is focused, so
  // typing a slash into another field doesn't yank focus.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey) return;
      const tag = (document.activeElement?.tagName ?? "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      if ((document.activeElement as HTMLElement | null)?.isContentEditable) return;
      e.preventDefault();
      searchRef.current?.focus();
      searchRef.current?.select();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const total = data?.length ?? 0;
  const showCount = filtered.length;

  return (
    <div className="flex flex-col gap-6" data-testid="catalog-lens">
      {/* Page header */}
      <header className="flex flex-col gap-1">
        <div className="flex items-baseline justify-between gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">Catalog</h1>
          <div className="flex items-center gap-3">
            <div
              className="text-xs text-muted-foreground"
              data-testid="catalog-count"
            >
              {isLoading && !data ? (
                <span>Loading…</span>
              ) : (
                <>
                  <span className="tabular-nums font-medium text-foreground">
                    {showCount}
                  </span>{" "}
                  of <span className="tabular-nums">{total}</span> components
                </>
              )}
            </div>
            <CreateComponentButton />
          </div>
        </div>
        <p className="max-w-2xl text-sm text-muted-foreground">
          Browse every component in the library. Hover a card to peek at its
          live rendition, click through to inspect props, prose, and states.
        </p>
      </header>

      {/* Search + sort toolbar */}
      <div className="flex flex-wrap items-center gap-3 rounded-xl border bg-card/40 px-3 py-2">
        <div className="relative max-w-md flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            ref={searchRef}
            value={state.search}
            onChange={(e) => dispatch({ type: "set_search", value: e.target.value })}
            placeholder="Search slug, name, prose, tags…  (press /)"
            aria-label="Search components"
            className="pl-9"
            data-testid="catalog-search"
          />
        </div>

        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <span>Sort</span>
          <Select
            value={state.sort}
            onValueChange={(value) =>
              dispatch({ type: "set_sort", value: value as SortKey })
            }
          >
            <SelectTrigger
              size="sm"
              className="text-xs"
              data-testid="catalog-sort"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {SORT_OPTIONS.map((o) => (
                <SelectItem key={o.value} value={o.value}>
                  {o.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {/* Mobile-only chip bar — replaces the 224px desktop rail at <md.
          Sits above the grid so the entire facet vocabulary stays one tap
          away without consuming horizontal space. */}
      <FilterChipBar
        state={state}
        dispatch={dispatch}
        isFiltered={isFiltered}
        facetCounts={facetCounts}
      />

      <div className="flex min-h-0 flex-1 gap-6">
        <FilterRail
          state={state}
          dispatch={dispatch}
          isFiltered={isFiltered}
          facetCounts={facetCounts}
        />

        <div className="min-w-0 flex-1">
          <ComponentGrid
            components={filtered}
            isLoading={isLoading}
            error={error}
            onClearFilters={() => dispatch({ type: "clear" })}
            hasFilters={isFiltered}
          />
        </div>
      </div>
    </div>
  );
}
