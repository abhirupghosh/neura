"use client";

import { useCallback, useMemo } from "react";
import { usePathname, useRouter } from "next/navigation";

import type { InsightCompare, InsightPanelKey } from "@/lib/api/productivity";
import {
  lensFor,
  parseInsight,
  serializeInsight,
  type InsightState,
} from "@/lib/productivity-filters";

export interface PanelInsightState {
  lens: string;
  compare: InsightCompare;
  /** Selected bar key when this panel's drawer is open. */
  selectedKey: string | undefined;
  setLens: (lens: string) => void;
  setCompare: (compare: InsightCompare) => void;
  select: (key: string | undefined) => void;
}

/**
 * URL-backed state for one insight panel: its lens, the shared Compare
 * mode, and the open drawer's key. Writes with `replace` so lens flicks do
 * not pile up history entries.
 */
export function usePanelInsightState(
  panel: InsightPanelKey,
  searchParams: URLSearchParams,
): PanelInsightState {
  const router = useRouter();
  const pathname = usePathname() ?? "/productivity";
  const state = useMemo(() => parseInsight(searchParams), [searchParams]);
  const lens = lensFor(state, panel);
  const selectedKey = state.panel === panel ? state.key : undefined;

  const write = useCallback(
    (next: InsightState) => {
      const q = serializeInsight(next, searchParams).toString();
      router.replace(q ? `${pathname}?${q}` : pathname, { scroll: false });
    },
    [router, pathname, searchParams],
  );

  return {
    lens,
    compare: state.compare,
    selectedKey,
    // A lens change closes any open drawer: its key belonged to the old lens.
    setLens: (l) => write({ panel, lens: l, compare: state.compare }),
    setCompare: (c) =>
      write({ ...state, compare: c }),
    select: (key) => write({ panel, lens, compare: state.compare, key }),
  };
}
