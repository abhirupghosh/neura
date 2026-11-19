/**
 * The panel polls a pending metadata backfill a bounded number of times, and
 * only fetches count: re-renders (typing) neither spend polls nor stop them.
 */
import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";
import useSWR, { SWRConfig } from "swr";

import type { ReviewPanelResponse } from "@/lib/api/reviews";

import { BACKFILL_REFRESH_MS, MAX_BACKFILL_POLLS } from "../review-format";
import { usePanelRefresh } from "../use-panel-refresh";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

// A reviewed PR whose metadata is still being backfilled.
const PENDING = {
  repo: "o/r",
  pr_number: 1,
  run: { id: "r", status: "completed" },
  findings: [],
  jobs: [],
  pr: null,
} as unknown as ReviewPanelResponse;

let container: HTMLDivElement;
let root: Root;
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true });
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});
afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.useRealTimers();
});

describe("usePanelRefresh", () => {
  it("polls a pending backfill a bounded number of times, whatever re-renders happen", async () => {
    const fetcher = vi.fn(async () => PENDING);
    function Panel({ tick }: { tick: number }) {
      useSWR(["review-panel", "o", "r", 1], fetcher, usePanelRefresh());
      return <span>{tick}</span>;
    }
    const render = (tick: number) =>
      act(async () => {
        root.render(
          <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
            <Panel tick={tick} />
          </SWRConfig>
        );
      });
    await render(0);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    // Keystroke-like re-renders between polls.
    for (let tick = 1; tick <= 20; tick++) await render(tick);
    expect(fetcher).toHaveBeenCalledTimes(1);
    for (let i = 0; i < MAX_BACKFILL_POLLS + 3; i++) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(BACKFILL_REFRESH_MS);
      });
    }
    expect(fetcher).toHaveBeenCalledTimes(1 + MAX_BACKFILL_POLLS);
  });
});
