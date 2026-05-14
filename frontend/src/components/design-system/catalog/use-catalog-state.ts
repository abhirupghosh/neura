"use client";

/**
 * Local catalog state — search, faceted filters, sort. Lives entirely
 * inside the lens (the shell topbar is not wired to a shared context yet,
 * so the lens owns its own search/filter UI).
 */

import { useMemo, useReducer } from "react";
import type {
  BlockStatus,
  ComponentCategory,
  DSComponent,
} from "@/lib/design-system/types";

export const COMPONENT_CATEGORIES: ComponentCategory[] = [
  "action",
  "data_display",
  "disclosure",
  "feedback",
  "form",
  "layout",
  "media",
  "navigation",
  "overlay",
  "typography",
  "utility",
];

export const BLOCK_STATUSES: BlockStatus[] = [
  "draft",
  "proposed",
  "approved",
  "rejected",
  "deprecated",
];

export type SortKey =
  | "recently_updated"
  | "name_asc"
  | "status_draft_first"
  | "most_used";

export interface CatalogState {
  search: string;
  categories: Set<ComponentCategory>;
  statuses: Set<BlockStatus>;
  hasLive: boolean;
  sort: SortKey;
}

export type CatalogAction =
  | { type: "set_search"; value: string }
  | { type: "toggle_category"; value: ComponentCategory }
  | { type: "toggle_status"; value: BlockStatus }
  | { type: "toggle_has_live" }
  | { type: "set_sort"; value: SortKey }
  | { type: "clear" };

function toggleInSet<T>(set: Set<T>, value: T): Set<T> {
  const next = new Set(set);
  if (next.has(value)) {
    next.delete(value);
  } else {
    next.add(value);
  }
  return next;
}

function reducer(state: CatalogState, action: CatalogAction): CatalogState {
  switch (action.type) {
    case "set_search":
      return { ...state, search: action.value };
    case "toggle_category":
      return { ...state, categories: toggleInSet(state.categories, action.value) };
    case "toggle_status":
      return { ...state, statuses: toggleInSet(state.statuses, action.value) };
    case "toggle_has_live":
      return { ...state, hasLive: !state.hasLive };
    case "set_sort":
      return { ...state, sort: action.value };
    case "clear":
      return initialState();
  }
}

function initialState(): CatalogState {
  return {
    search: "",
    categories: new Set(),
    statuses: new Set(),
    hasLive: false,
    sort: "recently_updated",
  };
}

export function useCatalogState() {
  const [state, dispatch] = useReducer(reducer, undefined, initialState);
  const isFiltered =
    state.search.length > 0 ||
    state.categories.size > 0 ||
    state.statuses.size > 0 ||
    state.hasLive;
  return { state, dispatch, isFiltered };
}

/**
 * Apply all client-side filters, search, and sort to the raw component list.
 * Kept pure (and exported) so the unit-of-work is easy to reason about and
 * is testable from a Playwright fixture if we ever need it.
 */
export function applyFilters(
  components: DSComponent[] | undefined,
  state: CatalogState,
): DSComponent[] {
  if (!components) return [];

  const needle = state.search.trim().toLowerCase();

  const filtered = components.filter((c) => {
    if (state.categories.size > 0) {
      if (!c.category || !state.categories.has(c.category)) return false;
    }
    if (state.statuses.size > 0) {
      if (!state.statuses.has(c.status)) return false;
    }
    if (state.hasLive && !c.canonical_prototype_id) return false;

    if (needle) {
      const haystack = [
        c.slug,
        c.name,
        c.when_used,
        c.how_behaves,
        c.interactions,
        c.information,
        ...(c.tags ?? []),
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      if (!haystack.includes(needle)) return false;
    }

    return true;
  });

  switch (state.sort) {
    case "name_asc":
      filtered.sort((a, b) => a.name.localeCompare(b.name));
      break;
    case "status_draft_first": {
      const order: Record<BlockStatus, number> = {
        draft: 0,
        proposed: 1,
        approved: 2,
        rejected: 3,
        deprecated: 4,
      };
      filtered.sort((a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9));
      break;
    }
    case "most_used":
      // No use_count column today; fall back to creation date desc so the
      // dropdown is honest about the seed data while still doing *something*.
      filtered.sort((a, b) =>
        (b.created_at ?? "").localeCompare(a.created_at ?? ""),
      );
      break;
    case "recently_updated":
    default:
      filtered.sort((a, b) =>
        (b.updated_at ?? "").localeCompare(a.updated_at ?? ""),
      );
      break;
  }

  return filtered;
}

/**
 * Count how many components match each category and status, used to render
 * "(N)" suffixes next to the facet checkboxes. The counts are computed
 * against the *other* facets (so toggling a category doesn't zero out the
 * other categories' counts).
 */
export function useFacetCounts(
  components: DSComponent[] | undefined,
  state: CatalogState,
) {
  return useMemo(() => {
    if (!components) {
      return {
        categories: new Map<ComponentCategory, number>(),
        statuses: new Map<BlockStatus, number>(),
        hasLive: 0,
      };
    }

    // For each facet axis, count against components that pass the *other*
    // facets — this gives the user a useful "if I added this filter, I'd
    // get N results" signal.
    const passOthersForCategory = (c: DSComponent) =>
      passFilters(c, state, { skipCategory: true });
    const passOthersForStatus = (c: DSComponent) =>
      passFilters(c, state, { skipStatus: true });
    const passOthersForHasLive = (c: DSComponent) =>
      passFilters(c, state, { skipHasLive: true });

    const cats = new Map<ComponentCategory, number>();
    const stats = new Map<BlockStatus, number>();
    let hasLive = 0;

    for (const c of components) {
      if (c.category && passOthersForCategory(c)) {
        cats.set(c.category, (cats.get(c.category) ?? 0) + 1);
      }
      if (passOthersForStatus(c)) {
        stats.set(c.status, (stats.get(c.status) ?? 0) + 1);
      }
      if (c.canonical_prototype_id && passOthersForHasLive(c)) {
        hasLive += 1;
      }
    }

    return { categories: cats, statuses: stats, hasLive };
  }, [components, state]);
}

function passFilters(
  c: DSComponent,
  state: CatalogState,
  skip: { skipCategory?: boolean; skipStatus?: boolean; skipHasLive?: boolean } = {},
): boolean {
  if (!skip.skipCategory && state.categories.size > 0) {
    if (!c.category || !state.categories.has(c.category)) return false;
  }
  if (!skip.skipStatus && state.statuses.size > 0) {
    if (!state.statuses.has(c.status)) return false;
  }
  if (!skip.skipHasLive && state.hasLive && !c.canonical_prototype_id) {
    return false;
  }
  const needle = state.search.trim().toLowerCase();
  if (needle) {
    const haystack = [
      c.slug,
      c.name,
      c.when_used,
      c.how_behaves,
      c.interactions,
      c.information,
      ...(c.tags ?? []),
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    if (!haystack.includes(needle)) return false;
  }
  return true;
}
