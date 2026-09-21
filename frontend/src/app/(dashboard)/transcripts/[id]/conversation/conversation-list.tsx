"use client";

/**
 * Windowed renderer for the conversation reader.
 *
 * NOT `EventListVirtual`. That component's ARIA contract is
 * `role="listbox"` / `role="option"` with `aria-activedescendant` — correct
 * for a row the reader SELECTS to open an inspector, wrong for prose. A
 * screen reader announcing "option, 3 of 412" over an assistant paragraph is
 * describing a picker that does not exist here. This is `role="log"`: a
 * readable region whose rows are content, not choices.
 *
 * What IS reused, by import rather than by copy, is the environment work that
 * list paid for: `scrollElementTo`, `FALLBACK_VIEWPORT_HEIGHT` and `OVERSCAN`,
 * plus the same three patterns — the `observeElementRect` fallback for a
 * zero-height viewport, the `measureElement` fallback that keeps the estimate
 * when the box measures 0, and the `(index, nonce)` de-duped one-shot
 * `scrollToIndex`. Without the first two, happy-dom renders zero rows and
 * every assertion about this list is vacuously true.
 *
 * Heights are genuinely variable — a prompt card, a tool card and a one-line
 * marker are nothing like each other — so `measureElement` is mandatory, not
 * an optimisation.
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  type KeyboardEventHandler,
  type ReactNode,
} from "react";
import {
  useVirtualizer,
  type Virtualizer,
  type VirtualizerOptions,
} from "@tanstack/react-virtual";

import { cn } from "@/lib/utils";

import {
  FALLBACK_VIEWPORT_HEIGHT,
  OVERSCAN,
  scrollElementTo,
} from "../../_components/event-list-virtual";
import type { ConversationRow } from "./model";

/**
 * Per-row height estimates. Only a starting point — `measureElement` corrects
 * every mounted row — but a bad estimate is what makes the scrollbar jump
 * while a long list settles, so they are sized from the real components: a
 * prompt card is a bordered passage, a text block is a paragraph or three, a
 * collapsed tool card is one line of chrome, a marker is a single rule.
 */
export const ROW_ESTIMATE = {
  prompt: 96,
  text: 120,
  tool: 44,
  subagent: 44,
  thinking: 32,
  marker: 28,
  rewind: 40,
} as const;

export function estimateConversationRowSize(rows: ConversationRow[]) {
  return (index: number) => {
    const row = rows[index];
    if (!row) return ROW_ESTIMATE.marker;
    if (row.kind === "prompt") return ROW_ESTIMATE.prompt;
    return ROW_ESTIMATE[row.block.kind] ?? ROW_ESTIMATE.marker;
  };
}

export interface ConversationListProps {
  rows: ConversationRow[];
  renderRow: (row: ConversationRow, index: number) => ReactNode;
  /** Index to bring into view once; re-request the same one by bumping `scrollNonce`. */
  scrollToIndex?: number | null;
  scrollNonce?: number;
  onScrollToIndexHandled?: () => void;
  /** Pin the viewport height instead of measuring it (tests, SSR). */
  viewportHeight?: number;
  className?: string;
  onKeyDown?: KeyboardEventHandler<HTMLDivElement>;
  "data-testid"?: string;
}

export function ConversationList({
  rows,
  renderRow,
  scrollToIndex,
  scrollNonce,
  onScrollToIndexHandled,
  viewportHeight,
  className,
  onKeyDown,
  "data-testid": testId,
}: ConversationListProps) {
  const scrollRef = useRef<HTMLDivElement>(null);

  const estimate = useMemo(() => estimateConversationRowSize(rows), [rows]);

  const observeElementRect = useMemo<
    NonNullable<VirtualizerOptions<HTMLDivElement, HTMLElement>["observeElementRect"]>
  >(
    () => (instance, cb) => {
      const element = instance.scrollElement;
      if (!element) return;
      const report = () => {
        const rect = element.getBoundingClientRect();
        const measured = rect.height || element.clientHeight || 0;
        cb({
          width: rect.width || element.clientWidth || 0,
          height: viewportHeight ?? (measured > 0 ? measured : FALLBACK_VIEWPORT_HEIGHT),
        });
      };
      report();
      if (typeof ResizeObserver === "undefined") {
        window.addEventListener("resize", report);
        return () => window.removeEventListener("resize", report);
      }
      const observer = new ResizeObserver(report);
      observer.observe(element);
      return () => observer.disconnect();
    },
    [viewportHeight],
  );

  // A row whose box measures zero is not a zero-height row, it is a row the
  // environment cannot measure. Keep the estimate rather than stacking every
  // row at the same offset.
  const measureElement = useCallback(
    (
      element: HTMLElement,
      _entry: ResizeObserverEntry | undefined,
      instance: Virtualizer<HTMLDivElement, HTMLElement>,
    ) => {
      const measured = element.getBoundingClientRect().height;
      if (measured > 0) return measured;
      const index = Number(element.dataset.index);
      return Number.isFinite(index) ? instance.options.estimateSize(index) : 0;
    },
    [],
  );

  const scrollToFn = useCallback<
    NonNullable<VirtualizerOptions<HTMLDivElement, HTMLElement>["scrollToFn"]>
  >((offset, options, instance) => {
    const element = instance.scrollElement;
    if (!element) return;
    scrollElementTo(element, offset, options);
  }, []);

  // Keyed by row identity, never by position: re-deriving the rows (toggling
  // plumbing, a page landing) must MOVE a row, not swap the component sitting
  // at its index and remount an open tool card as a marker.
  const getItemKey = useCallback(
    (index: number) => rows[index]?.rowId ?? index,
    [rows],
  );

  const virtualizer = useVirtualizer<HTMLDivElement, HTMLElement>({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: estimate,
    overscan: OVERSCAN,
    observeElementRect,
    measureElement,
    scrollToFn,
    getItemKey,
  });

  // One-shot scroll request (a deep link, a search hit). De-duping on the
  // index alone makes a REPEAT request inert — same index, no state change,
  // the row never comes back into view — so the pair `(index, nonce)` is what
  // gets de-duped.
  const handledRequest = useRef<string | null>(null);
  useEffect(() => {
    if (scrollToIndex == null || scrollToIndex < 0 || scrollToIndex >= rows.length) {
      handledRequest.current = null;
      return;
    }
    const request = `${scrollToIndex}:${scrollNonce ?? 0}`;
    if (handledRequest.current === request) return;
    handledRequest.current = request;
    virtualizer.scrollToIndex(scrollToIndex, { align: "start" });
    onScrollToIndexHandled?.();
  }, [scrollToIndex, scrollNonce, rows.length, virtualizer, onScrollToIndexHandled]);

  const virtualItems = virtualizer.getVirtualItems();

  return (
    <div
      ref={scrollRef}
      className={cn(
        "h-full min-h-0 flex-1 overflow-auto",
        "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
        className,
      )}
      onKeyDown={onKeyDown}
      // `log` is the reading-surface role: a region of content that grows at
      // the end. `tabIndex` keeps a scroll container reachable by keyboard
      // even when every row inside it has been unmounted by virtualization.
      role="log"
      tabIndex={0}
      aria-label="Conversation"
      data-testid={testId}
    >
      <div
        style={{
          height: `${virtualizer.getTotalSize()}px`,
          position: "relative",
          width: "100%",
        }}
      >
        {virtualItems.map((virtualItem) => {
          const row = rows[virtualItem.index];
          if (!row) return null;
          return (
            <div
              key={virtualItem.key}
              data-index={virtualItem.index}
              data-row-kind={row.kind === "prompt" ? "prompt" : row.block.kind}
              ref={virtualizer.measureElement}
              className="pb-2"
              style={{
                position: "absolute",
                top: 0,
                left: 0,
                width: "100%",
                transform: `translateY(${virtualItem.start}px)`,
              }}
            >
              {renderRow(row, virtualItem.index)}
            </div>
          );
        })}
      </div>
    </div>
  );
}
