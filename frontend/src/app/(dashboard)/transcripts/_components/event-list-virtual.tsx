"use client";

/**
 * Windowed renderer for the transcript event stream (Project 031, B2).
 *
 * The reader accumulates 200 events per "Load more" and a long session runs to
 * tens of thousands, so mapping the whole stream to DOM rows melts the page.
 * `EventListVirtual` owns the scroll container and only mounts the rows in (and
 * near) the viewport.
 *
 * Items arrive already flattened (`flattenStreamItems`): an expanded group is a
 * header row plus one row per member, never one row holding all of them —
 * otherwise opening a 400-event rewind mounts 400 rows inside a single virtual
 * item and windowing stops meaning anything.
 *
 * Heights are still *variable* on purpose: a group header carries more chrome
 * than an event row, and a rewound fork's first member carries an explanation
 * paragraph. Every row wrapper is handed to `virtualizer.measureElement`, so a
 * row that renders taller than its estimate re-measures instead of clipping or
 * overlapping.
 *
 * Two escape hatches exist for non-browser environments (happy-dom in tests,
 * the first paint before layout): `viewportHeight` pins the scroll viewport, and
 * both the rect observer and `measureElement` fall back to the estimate when the
 * DOM reports a zero box. Without them a zero-height viewport renders zero rows
 * and every assertion about this list would be vacuously true.
 *
 * Virtualization breaks two things a plain list got for free, so this component
 * has to hand them back:
 *
 *  - **A keyboard entry point.** A roving tabindex puts exactly one row in the
 *    tab order, and after any real scroll that row is not mounted — so Tab would
 *    skip the entire stream and the arrow-key handler could never fire. The
 *    scroll container is therefore a `role="listbox"` with `tabIndex=0`: it is
 *    focusable no matter which rows are mounted, and it carries
 *    `aria-activedescendant` so assistive tech is told which row is current.
 *    `renderItem` also receives `isFirstRendered`, so the caller can put the
 *    roving tabindex on the first *mounted* row instead of hard-coding index 0.
 *  - **Stable row identity.** Keying rows by position makes a re-derived stream
 *    (filtering, searching, toggling plumbing) *swap* the component at an index
 *    rather than move it, remounting children whose item kind changed. Rows are
 *    keyed by item identity instead.
 */

import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  type CSSProperties,
  type KeyboardEventHandler,
  type ReactNode,
} from "react";
import {
  useVirtualizer,
  type Virtualizer,
  type VirtualizerOptions,
} from "@tanstack/react-virtual";

import { cn } from "@/lib/utils";

import type { VirtualStreamItem } from "./event-stream";

/** A single collapsed event row: badge + one truncated line. */
export const EVENT_ROW_ESTIMATE = 34;
/** A group/fork header row, which carries a little more chrome. */
export const GROUP_HEADER_ESTIMATE = 40;
/** Assumed viewport before the scroll element has a measurable box. */
export const FALLBACK_VIEWPORT_HEIGHT = 600;
/** Rows kept mounted on each side of the viewport. */
export const OVERSCAN = 12;

/**
 * Scroll `element` the way `@tanstack/virtual-core`'s own `elementScroll`
 * does, plus a `scrollTop` fallback for environments without `scrollTo`
 * (happy-dom).
 *
 * `adjustments` is NOT pre-applied to `offset`. virtual-core computes
 * `_intendedScrollOffset = offset + (adjustments ?? 0)`, records that as where
 * it believes the element now sits, and passes BOTH values to `scrollToFn` —
 * so a custom function that ignores the argument desynchronises the
 * virtualizer from the DOM. It is the scroll-anchoring channel: when an item
 * ABOVE the viewport re-measures taller or shorter than its estimate (a
 * plumbing group being expanded, a fork header wrapping to two lines),
 * virtual-core asks for a corrected offset that keeps the visible content
 * still. Writing the uncorrected one makes the reader visibly jump to
 * different content while measurement settles.
 *
 * `behavior` is forwarded for the same reason — it is the caller's, not ours.
 */
export function scrollElementTo(
  element: Pick<HTMLElement, "scrollTop"> & {
    scrollTo?: (options: ScrollToOptions) => void;
  },
  offset: number,
  options?: { adjustments?: number; behavior?: ScrollBehavior },
): void {
  const top = offset + (options?.adjustments ?? 0);
  if (typeof element.scrollTo === "function") {
    element.scrollTo({ top, behavior: options?.behavior });
  } else {
    element.scrollTop = top;
  }
}

export function estimateStreamItemSize(items: VirtualStreamItem[]) {
  return (index: number) =>
    items[index]?.kind === "group-header" ? GROUP_HEADER_ESTIMATE : EVENT_ROW_ESTIMATE;
}

/**
 * Identity of a stream item, independent of its position.
 *
 * `@tanstack/react-virtual` keys rows by index by default, so a re-derived
 * stream reuses the component at each index and only swaps its props — which
 * remounts the child whenever the item *kind* at that index changed
 * (EventRow → PlumbingGroup → ForkGroup). That is the common case: the first
 * keystroke in the search field re-derives the whole stream.
 */
export function streamItemKey(
  item: VirtualStreamItem | undefined,
  index: number,
): string | number {
  if (!item) return index;
  if (item.kind === "event") return `event:${item.event.id}`;
  if (item.kind === "group-member") return `member:${item.event.id}`;
  return `${item.groupKind}-header:${item.id}`;
}

/** Extra per-row context `renderItem` needs but cannot derive on its own. */
export interface RenderItemMeta {
  /** First row currently mounted — the only safe home for a roving tabindex. */
  isFirstRendered: boolean;
  /** DOM id of this row's `role="option"` wrapper, for `aria-activedescendant`. */
  id: string;
}

export interface EventListVirtualProps {
  items: VirtualStreamItem[];
  renderItem: (item: VirtualStreamItem, index: number, meta: RenderItemMeta) => ReactNode;
  /** Index whose row wrapper `aria-activedescendant` should point at. */
  activeIndex?: number | null;
  /** Index to bring into view once; cleared by `onScrollToIndexHandled`. */
  scrollToIndex?: number | null;
  /** Bump to re-request the SAME index (e.g. re-clicking a search hit). */
  scrollNonce?: number;
  onScrollToIndexHandled?: () => void;
  /** Override the per-index height estimate (tests, or a future density mode). */
  estimateSize?: (index: number) => number;
  /** Pin the viewport height instead of measuring it (tests, SSR). */
  viewportHeight?: number;
  className?: string;
  onKeyDown?: KeyboardEventHandler<HTMLDivElement>;
  "aria-label"?: string;
  "data-testid"?: string;
}

export function EventListVirtual({
  items,
  renderItem,
  activeIndex,
  scrollToIndex,
  scrollNonce,
  onScrollToIndexHandled,
  estimateSize,
  viewportHeight,
  className,
  onKeyDown,
  "aria-label": ariaLabel,
  "data-testid": testId,
}: EventListVirtualProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const listId = useId();
  const optionId = useCallback((index: number) => `${listId}-opt-${index}`, [listId]);

  // Recomputed only when `items` changes, which is exactly when the
  // virtualizer should re-estimate anyway.
  const estimate = useMemo(
    () => estimateSize ?? estimateStreamItemSize(items),
    [estimateSize, items],
  );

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
  // item at the same offset.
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

  const getItemKey = useCallback(
    (index: number) => streamItemKey(items[index], index),
    [items],
  );

  const virtualizer = useVirtualizer<HTMLDivElement, HTMLElement>({
    count: items.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: estimate,
    overscan: OVERSCAN,
    observeElementRect,
    measureElement,
    scrollToFn,
    getItemKey,
  });

  // `scrollToIndex` is a one-shot request (deep link, keyboard move, a click on
  // a session-search hit).
  //
  // De-duping on the index alone makes a *repeat* request inert: clicking the
  // same hit again after scrolling away sets the same `focusedIndex`, React
  // sees no state change, and the row never comes back into view. `scrollNonce`
  // is the parent's way of saying "I mean it again" — the pair (index, nonce)
  // is what gets de-duped, so an unchanged render is still a no-op.
  const handledRequest = useRef<string | null>(null);
  useEffect(() => {
    if (scrollToIndex == null || scrollToIndex < 0 || scrollToIndex >= items.length) {
      handledRequest.current = null;
      return;
    }
    const request = `${scrollToIndex}:${scrollNonce ?? 0}`;
    if (handledRequest.current === request) return;
    handledRequest.current = request;
    virtualizer.scrollToIndex(scrollToIndex, { align: "auto" });
    onScrollToIndexHandled?.();
  }, [scrollToIndex, scrollNonce, items.length, virtualizer, onScrollToIndexHandled]);

  const virtualItems = virtualizer.getVirtualItems();
  const firstRenderedIndex = virtualItems[0]?.index ?? -1;
  // Only point at a row that is actually mounted: `aria-activedescendant`
  // naming a missing id is ignored, and worse, keeps the previous value alive
  // in some screen readers.
  const activeDescendant =
    activeIndex != null && virtualItems.some((v) => v.index === activeIndex)
      ? optionId(activeIndex)
      : undefined;

  return (
    <div
      ref={scrollRef}
      className={cn(
        "h-full min-h-0 flex-1 overflow-auto overscroll-none",
        "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
        className,
      )}
      onKeyDown={onKeyDown}
      // The list is a composite widget, so it owns a single tab stop and the
      // arrow keys move within it. Without `role`, `aria-label` on a generic
      // element is not exposed at all; without `tabIndex`, there is no way into
      // the stream once the roving row has been unmounted by virtualization.
      role="listbox"
      tabIndex={0}
      aria-label={ariaLabel}
      aria-activedescendant={activeDescendant}
      data-testid={testId}
    >
      <div
        className="relative h-var w-full"
        style={{ "--size": `${virtualizer.getTotalSize()}px` } as CSSProperties}
      >
        {virtualItems.map((virtualItem) => {
          const item = items[virtualItem.index];
          if (!item) return null;
          return (
            <div
              key={virtualItem.key}
              id={optionId(virtualItem.index)}
              role="option"
              aria-selected={activeIndex === virtualItem.index}
              data-index={virtualItem.index}
              ref={virtualizer.measureElement}
              className="absolute top-0 left-0 w-full shift-var pb-1"
              style={
                { "--shift": `translateY(${virtualItem.start}px)` } as CSSProperties
              }
            >
              {renderItem(item, virtualItem.index, {
                isFirstRendered: virtualItem.index === firstRenderedIndex,
                id: optionId(virtualItem.index),
              })}
            </div>
          );
        })}
      </div>
    </div>
  );
}
