"use client";

import { useCallback, useRef, useState } from "react";

import type { ReviewPanelResponse } from "@/lib/api/reviews";

import { panelRefreshMs } from "./review-format";

/**
 * SWR refresh settings for the review panel. The interval is a number kept in
 * state and recomputed only when a fetch succeeds, so the bounded backfill
 * polls count fetches, not re-renders. (SWR evaluates a function interval only
 * when its timer effect re-runs, which an inline callback does on every render
 * and a stable one never does after the first, empty-cache call.)
 */
export function usePanelRefresh(): {
  refreshInterval: number;
  onSuccess: (data: ReviewPanelResponse) => void;
} {
  const backfillPolls = useRef(0);
  const [refreshInterval, setRefreshInterval] = useState(0);
  const onSuccess = useCallback((data: ReviewPanelResponse) => {
    setRefreshInterval(panelRefreshMs(data, backfillPolls));
  }, []);
  return { refreshInterval, onSuccess };
}
