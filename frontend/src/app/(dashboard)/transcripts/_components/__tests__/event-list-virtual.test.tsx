/**
 * `EventListVirtual` contracts that only make sense under virtualization
 * (Project 031, B2).
 *
 * The page-level tests drive a handful of rows, where every row is mounted and
 * the windowing is invisible. These exercise the two things windowing actually
 * broke: rows leaving the DOM, and repeat scroll requests for an index the
 * list is already parked on.
 */

import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import {
  EVENT_ROW_ESTIMATE,
  EventListVirtual,
  GROUP_HEADER_ESTIMATE,
  estimateStreamItemSize,
  scrollElementTo,
  streamItemKey,
} from "../event-list-virtual";
import type { TelemetryEvent } from "@/lib/api/telemetry";
import type { VirtualStreamItem } from "../event-stream";

function telemetryEvent(seq: number): TelemetryEvent {
  return {
    id: `event-${seq}`,
    session_id: "session-1",
    seq,
    type: "user_message",
    payload: { _summary: true, text: `Prompt ${seq}.` },
    payload_mode: "summary",
    occurred_at: "2026-06-02T12:00:00Z",
    ingested_at: "2026-06-02T12:00:01Z",
  } as TelemetryEvent;
}

function eventItem(seq: number): VirtualStreamItem {
  return { kind: "event", event: telemetryEvent(seq) };
}

function headerItem(
  id: string,
  groupKind: "group" | "fork",
  seqs: number[],
  expanded = false,
): VirtualStreamItem {
  return {
    kind: "group-header",
    id,
    groupKind,
    events: seqs.map(telemetryEvent),
    counts: { user_message: seqs.length },
    expanded,
  };
}

function memberItem(groupId: string, seq: number): VirtualStreamItem {
  const event = telemetryEvent(seq);
  return {
    kind: "group-member",
    id: `${groupId}:${event.id}`,
    groupId,
    groupKind: "fork",
    event,
    isFirst: false,
    isLast: false,
  };
}

describe("EventListVirtual", () => {
  let container: HTMLDivElement;
  let root: Root;
  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
    vi.restoreAllMocks();
  });

  function list(): HTMLElement | null {
    return container.querySelector("[data-testid='stream']");
  }

  async function render(
    props: Partial<React.ComponentProps<typeof EventListVirtual>> = {},
    items: VirtualStreamItem[] = Array.from({ length: 400 }, (_, i) => eventItem(i + 1)),
  ) {
    await act(async () => {
      root.render(
        <EventListVirtual
          items={items}
          data-testid="stream"
          aria-label="Event stream"
          renderItem={(item, index, meta) => (
            <button type="button" data-testid="row" tabIndex={meta.isFirstRendered ? 0 : -1}>
              {item.kind === "event" ? item.event.seq : index}
            </button>
          )}
          {...props}
        />,
      );
    });
  }

  it("exposes composite-widget semantics so the list is reachable and announced", async () => {
    await render();

    expect(list()?.getAttribute("role")).toBe("listbox");
    expect(list()?.tabIndex).toBe(0);
    // `aria-label` on a role-less generic element is not exposed at all, which
    // is what the label used to be sitting on.
    expect(list()?.getAttribute("aria-label")).toBe("Event stream");
    const options = container.querySelectorAll("[role='option']");
    expect(options.length).toBeGreaterThan(0);
    expect(options.length).toBeLessThan(400);
  });

  it("points aria-activedescendant at the active row, and only while it is mounted", async () => {
    await render({ activeIndex: 2 });

    const active = list()?.getAttribute("aria-activedescendant");
    expect(active).toBeTruthy();
    expect(document.getElementById(active ?? "")?.getAttribute("aria-selected")).toBe("true");

    // An index far outside the window must not name an element that is not
    // there — a dangling id is ignored, or worse, leaves a stale value live.
    await render({ activeIndex: 5000 });
    expect(list()?.getAttribute("aria-activedescendant")).toBeNull();
  });

  it("re-scrolls when the same index is requested again with a new nonce", async () => {
    // Regression: de-duping on the index alone made a repeat request inert, so
    // clicking an already-selected search hit after scrolling away did nothing.
    // `onScrollToIndexHandled` fires exactly once per request the component
    // actually acts on, which is the observable that matters here — happy-dom
    // reports a zero scroll box, so the resulting offset is not meaningful.
    const handled = vi.fn();
    await render({ scrollToIndex: 200, scrollNonce: 1, onScrollToIndexHandled: handled });
    expect(handled).toHaveBeenCalledTimes(1);

    // A re-render with the same request is correctly de-duped.
    await render({ scrollToIndex: 200, scrollNonce: 1, onScrollToIndexHandled: handled });
    expect(handled).toHaveBeenCalledTimes(1);

    // Same index, NEW nonce: the repeat request is honoured. Without the
    // nonce this stays at 1 — which is the reader clicking a hit and nothing
    // happening at all.
    await render({ scrollToIndex: 200, scrollNonce: 2, onScrollToIndexHandled: handled });
    expect(handled).toHaveBeenCalledTimes(2);

    // And a genuinely different index still works without a nonce bump.
    await render({ scrollToIndex: 42, scrollNonce: 2, onScrollToIndexHandled: handled });
    expect(handled).toHaveBeenCalledTimes(3);
  });

  it("applies the virtualizer's scroll adjustments and honours its behavior", () => {
    // Regression: the custom `scrollToFn` dropped its options argument, so it
    // wrote the UNadjusted offset while virtual-core recorded
    // `offset + adjustments` as the element's new position. `adjustments` is
    // the anchoring channel — an item above the viewport re-measuring asks for
    // a corrected offset so the visible content stays put — and discarding it
    // makes the reader jump during measurement. The callback-count test above
    // cannot see this: happy-dom reports a zero scroll box, so the arguments
    // handed to `scrollTo` are the only observable.
    const scrollTo = vi.fn();
    const element = { scrollTo, scrollTop: 0 } as unknown as HTMLElement;

    scrollElementTo(element, 1_000, { adjustments: -120, behavior: "smooth" });
    expect(scrollTo).toHaveBeenCalledWith({ top: 880, behavior: "smooth" });

    // Absent adjustment is 0, not "ignore the argument".
    scrollElementTo(element, 640, { adjustments: undefined, behavior: undefined });
    expect(scrollTo).toHaveBeenLastCalledWith({ top: 640, behavior: undefined });

    scrollElementTo(element, 512);
    expect(scrollTo).toHaveBeenLastCalledWith({ top: 512, behavior: undefined });
  });

  it("falls back to scrollTop, still adjusted, when scrollTo is absent", () => {
    const element = { scrollTop: 0 } as unknown as HTMLElement;
    scrollElementTo(element, 300, { adjustments: 45 });
    expect(element.scrollTop).toBe(345);
  });

  it("keys rows by item identity, not position", async () => {
    // Keying by index makes a re-derived stream swap the component at each
    // index rather than move it, remounting children whose kind changed — which
    // is what let a remount steal DOM focus.
    const items = [eventItem(1), eventItem(2)];
    expect(streamItemKey(items[0], 0)).toBe("event:event-1");
    expect(streamItemKey(items[1], 1)).toBe("event:event-2");
    // Same item at a different position keeps its identity.
    expect(streamItemKey(items[0], 7)).toBe("event:event-1");
    // A missing item degrades to the index rather than throwing.
    expect(streamItemKey(undefined, 3)).toBe(3);
  });

  it("keys a group header by its group and a member by its event", () => {
    // A header and its members sit at adjacent indices once the group is
    // expanded, so their keys have to be distinct from each other AND stable
    // when the group above them opens or closes and shifts every position.
    const header = headerItem("fork-a-1-2", "fork", [1, 2], true);
    expect(streamItemKey(header, 0)).toBe("fork-header:fork-a-1-2");
    expect(streamItemKey(headerItem("group-3-4", "group", [3, 4]), 9)).toBe(
      "group-header:group-3-4",
    );
    expect(streamItemKey(memberItem("fork-a-1-2", 1), 1)).toBe("member:event-1");
    expect(streamItemKey(memberItem("fork-a-1-2", 1), 77)).toBe("member:event-1");
  });

  it("estimates a member at event height and only the header at header height", () => {
    // Estimating every non-event row as a header made an expanded group's rows
    // 40px tall in the virtualizer's model and 34px in the DOM, so the list
    // over-reserved space until every row had been measured.
    const items = [
      headerItem("fork-a-1-2", "fork", [1, 2], true),
      memberItem("fork-a-1-2", 1),
      memberItem("fork-a-1-2", 2),
      eventItem(3),
    ];
    const estimate = estimateStreamItemSize(items);
    expect(estimate(0)).toBe(GROUP_HEADER_ESTIMATE);
    expect(estimate(1)).toBe(EVENT_ROW_ESTIMATE);
    expect(estimate(2)).toBe(EVENT_ROW_ESTIMATE);
    expect(estimate(3)).toBe(EVENT_ROW_ESTIMATE);
  });
});
