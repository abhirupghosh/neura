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
  type Ref,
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
    if (row.kind === "wall") return ROW_ESTIMATE.tool;
    return ROW_ESTIMATE[row.block.kind] ?? ROW_ESTIMATE.marker;
  };
}

/** The seq a row stands for, for "which turn is in view". */
export function conversationRowSeq(row: ConversationRow | undefined): number | null {
  if (!row) return null;
  if (row.kind === "prompt") return row.turn.prompt?.seq ?? row.turn.startSeq;
  if (row.kind === "wall") return row.wall.entries[0]?.members[0]?.seq ?? null;
  return row.block.seq;
}

/**
 * How close to the end of the loaded rows counts as "reading the end".
 * Twenty rows is roughly a screenful of tool cards: far enough ahead that the
 * next page is usually in the browser before the reader would have hit the
 * floor, near enough that idle scrolling in the middle never pages.
 */
export const END_THRESHOLD = 20;

export interface ConversationListProps {
  rows: ConversationRow[];
  renderRow: (row: ConversationRow, index: number) => ReactNode;
  /** Index to bring into view once; re-request the same one by bumping `scrollNonce`. */
  scrollToIndex?: number | null;
  scrollNonce?: number;
  onScrollToIndexHandled?: () => void;
  /**
   * Fired once the window reaches within `endThreshold` rows of the end.
   * Replaces a "Load more" button: paging is a property of reading to the
   * bottom, not a thing the reader should have to ask for.
   */
  onReachEnd?: () => void;
  endThreshold?: number;
  /**
   * Changes whenever the row list is REPLACED rather than appended to.
   *
   * The paging guard below records the row count a page was asked at, and a
   * replacement can put the list back on a count it has already recorded —
   * "Back to start" restores the cached first page byte for byte, so
   * `rows.length` returns to exactly the value that was last requested. No
   * key derived from the rows themselves can tell those two states apart
   * (they ARE the same rows), which is why the signal has to come from the
   * loader: the caller passes whatever identifies the current window, and a
   * change to it retires the guard.
   */
  pagingToken?: string | number | null;
  /** Pin the viewport height instead of measuring it (tests, SSR). */
  viewportHeight?: number;
  /** The list's scrollport, so a rail wheel can move it. */
  scrollerRef?: Ref<HTMLDivElement | null>;
  /**
   * Seq of the first row that intersects the scrollport. A turn stays
   * current until the next turn's seq reaches this.
   */
  onVisibleSeq?: (seq: number | null) => void;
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
  onReachEnd,
  endThreshold = END_THRESHOLD,
  pagingToken = null,
  viewportHeight,
  scrollerRef,
  onVisibleSeq,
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

  /*
   * Scroll-driven paging. The window's last mounted index is the only honest
   * "how far has the reader got" signal a virtualized list has — the scroll
   * offset is in pixels over rows whose heights are still being measured.
   *
   * Guarded on the ROW COUNT, not on a boolean: the caller's `loadMore` is
   * already a no-op once the watermark is exhausted, but this effect re-runs
   * on every re-render that keeps the last index parked at the end, and an
   * unguarded call would thrash React state (and, on a live session, re-enter
   * the page accumulator) for as long as the reader sits at the bottom. One
   * request per page: the count only moves when a page actually lands.
   */
  const lastRequestedLength = useRef(0);
  /*
   * ...which makes the guard WRONG on its own once the list can be replaced.
   * `reset()` ("Back to start") and `jumpTo()` both drop the page accumulator,
   * so the count walks back onto a value already recorded and the guard blocks
   * the next auto-page for good — with `onReachEnd` never firing, no stall
   * timer is armed either, so not even the manual fallback appears. Declared
   * BEFORE the paging effect so it has already run when that one re-checks in
   * the same commit.
   */
  useEffect(() => {
    lastRequestedLength.current = 0;
  }, [pagingToken]);

  const lastVisibleIndex = virtualItems.at(-1)?.index ?? -1;

  const scrollOffset = virtualizer.scrollOffset ?? 0;
  const firstVisible = virtualItems.find((item) => item.start + item.size > scrollOffset);
  const visibleSeq = conversationRowSeq(rows[firstVisible?.index ?? -1]);
  const onVisibleSeqRef = useRef(onVisibleSeq);
  onVisibleSeqRef.current = onVisibleSeq;
  const reportedSeq = useRef<number | null | undefined>(undefined);
  useEffect(() => {
    if (reportedSeq.current === visibleSeq) return;
    reportedSeq.current = visibleSeq;
    onVisibleSeqRef.current?.(visibleSeq);
  }, [visibleSeq]);
  useEffect(() => {
    if (!onReachEnd) return;
    if (rows.length === 0) return;
    if (lastVisibleIndex < rows.length - endThreshold) return;
    if (lastRequestedLength.current === rows.length) return;
    lastRequestedLength.current = rows.length;
    onReachEnd();
  }, [onReachEnd, rows.length, lastVisibleIndex, endThreshold]);

  return (
    <div
      ref={(node) => {
        scrollRef.current = node;
        if (typeof scrollerRef === "function") scrollerRef(node);
        else if (scrollerRef) scrollerRef.current = node;
      }}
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
              data-row-kind={
                row.kind === "prompt" ? "prompt" : row.kind === "wall" ? "wall" : row.block.kind
              }
              // The event this row stands for, so anything holding a `seq` —
              // a deep link, an e2e assertion, a search hit — can address the
              // reading surface directly instead of counting positions.
              data-seq={conversationRowSeq(row) ?? undefined}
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
