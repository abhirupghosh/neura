/**
 * `ConversationView` contracts (Project 031, L2-2).
 *
 * The folding is `model.test.ts`'s subject and the windowing mechanics are
 * `event-list-virtual.test.tsx`'s; what is asserted here is the container's
 * own job — that the rows come out in order, that the plumbing toggle
 * re-flattens without re-folding, that pagination appends, and that the
 * error/empty states are the ones the Events view already earned.
 */

import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import {
  useTelemetryEventPayload,
  useTelemetryEvents,
  useTelemetrySession,
  useTelemetrySessionBranches,
  useTelemetrySessionEventSearch,
  useTelemetrySessionTree,
  useTelemetrySessionTurns,
  type EventListResponse,
  type SessionEventSearchResponse,
  type TelemetryEvent,
  type TelemetrySessionTurn,
} from "@/lib/api/telemetry";

import { ConversationList } from "./conversation-list";
import { ConversationView } from "./conversation-view";
import * as model from "./model";

let mockParamsId = "session-1";
let mockSearchParams = "";
let mockPathname: string | null = null;

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: mockParamsId }),
  usePathname: () => mockPathname ?? `/transcripts/${mockParamsId}`,
  useSearchParams: () => new URLSearchParams(mockSearchParams),
}));

vi.mock("next/link", () => ({
  // Spreads the REST of the props: destructuring only `href`/`className`
  // silently swallowed everything else a link carries (`title`, `data-*`),
  // so an assertion about them could never fail here no matter what shipped.
  default: ({
    children,
    href,
    ...rest
  }: {
    children: React.ReactNode;
    href: string;
  } & React.AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

vi.mock("@/components/charts/gantt", () => ({
  GanttChart: () => <div data-testid="gantt-chart" />,
}));

vi.mock("@/lib/api/telemetry", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/telemetry")>(
    "@/lib/api/telemetry",
  );
  return {
    ...actual,
    useTelemetryEventPayload: vi.fn(),
    useTelemetryEvents: vi.fn(),
    useTelemetrySession: vi.fn(),
    useTelemetrySessionTree: vi.fn(),
    // No digest unless a test says otherwise: the panel renders nothing.
    useTelemetrySessionDigest: vi.fn(() => ({ data: undefined })),
    useTelemetrySessionBranches: vi.fn(),
    useTelemetrySessionEventSearch: vi.fn(),
    useTelemetrySessionTurns: vi.fn(),
  };
});

const useTelemetryEventPayloadMock = vi.mocked(useTelemetryEventPayload);
const useTelemetryEventsMock = vi.mocked(useTelemetryEvents);
const useTelemetrySessionMock = vi.mocked(useTelemetrySession);
const useTelemetrySessionTreeMock = vi.mocked(useTelemetrySessionTree);
const useTelemetrySessionBranchesMock = vi.mocked(useTelemetrySessionBranches);
const useTelemetrySessionEventSearchMock = vi.mocked(useTelemetrySessionEventSearch);
const useTelemetrySessionTurnsMock = vi.mocked(useTelemetrySessionTurns);

/** Debounce the view applies before hitting the server-side session search. */
const SEARCH_DEBOUNCE_MS = 250;

/** How long a scroll-driven page may stay unanswered before the button returns. */
const PAGE_STALL_MS = 2000;

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

function event(
  seq: number,
  type: string,
  payload: Record<string, unknown>,
  extra: Partial<TelemetryEvent> = {},
): TelemetryEvent {
  return {
    id: `event-${seq}`,
    session_id: "session-1",
    seq,
    type,
    payload: { _summary: true, ...payload },
    payload_mode: "summary",
    occurred_at: "2026-06-02T12:00:00Z",
    ingested_at: "2026-06-02T12:00:01Z",
    ...extra,
  } as TelemetryEvent;
}

const prompt = (seq: number, text: string) =>
  event(seq, "user_message", { blocks: [{ type: "text", text }] }, { speaker: "human" });

const toolCall = (seq: number, id: string, name: string) =>
  event(seq, "assistant_message", {
    blocks: [{ type: "tool_use", id, name, input_summary: '{"command":"ls"}' }],
  });

const toolResult = (seq: number, id: string, text: string) =>
  event(seq, "user_message", {
    blocks: [{ type: "tool_result", tool_use_id: id, text }],
  });

/** Three turns, each with one tool call and its result. */
function threeTurns(): TelemetryEvent[] {
  const events: TelemetryEvent[] = [];
  for (let turn = 0; turn < 3; turn += 1) {
    const base = turn * 10;
    events.push(prompt(base + 1, `Prompt number ${turn + 1}`));
    events.push(toolCall(base + 2, `call-${turn}`, "Bash"));
    events.push(toolResult(base + 3, `call-${turn}`, `output ${turn}`));
  }
  return events;
}

function mockSession(tool = "claude") {
  useTelemetrySessionMock.mockReturnValue({
    data: {
      id: "session-1",
      tool,
      branch: "feat/reader",
      repo_matched: true,
      repo_full_name: "abhirupghosh/neura",
      repo_owner: null,
      repo_name: null,
      cwd: "/home/dev/neura",
      started_at: "2026-06-02T12:00:00Z",
      last_event_at: "2026-06-02T13:12:00Z",
    },
    error: undefined,
    isLoading: false,
    isValidating: false,
    mutate: vi.fn(),
  } as unknown as ReturnType<typeof useTelemetrySession>);
}

function mockEvents(
  page: Partial<EventListResponse> & { events: TelemetryEvent[] },
  overrides: { error?: unknown; isLoading?: boolean; mutate?: () => void } = {},
) {
  useTelemetryEventsMock.mockReturnValue({
    data: overrides.error ? undefined : { next_after_seq: null, ...page },
    error: overrides.error,
    isLoading: overrides.isLoading ?? false,
    isValidating: false,
    mutate: overrides.mutate ?? vi.fn(),
  } as unknown as ReturnType<typeof useTelemetryEvents>);
}

/** The on-demand `payload_mode=full` fetch behind a full diff / a clipped block. */
function mockEventPayload(state: {
  event?: TelemetryEvent;
  error?: { message: string };
  isLoading?: boolean;
  mutate?: () => void;
}) {
  useTelemetryEventPayloadMock.mockReturnValue({
    data: state.event ? { events: [state.event], next_after_seq: null } : undefined,
    error: state.error,
    isLoading: state.isLoading ?? false,
    isValidating: false,
    mutate: state.mutate ?? vi.fn(),
  } as unknown as ReturnType<typeof useTelemetryEventPayload>);
}

function mockSessionSearch(data: SessionEventSearchResponse | undefined) {
  useTelemetrySessionEventSearchMock.mockReturnValue({
    data,
    error: undefined,
    isLoading: false,
    isValidating: false,
    mutate: vi.fn(),
  } as ReturnType<typeof useTelemetrySessionEventSearch>);
}

function mockTurns(turns: TelemetrySessionTurn[]) {
  useTelemetrySessionTurnsMock.mockReturnValue({
    data: { turns, next_after_seq: null },
    error: undefined,
    isLoading: false,
    isValidating: false,
    mutate: vi.fn(),
  } as ReturnType<typeof useTelemetrySessionTurns>);
}

function humanTurn(
  seq: number,
  text: string,
  extra: Partial<TelemetrySessionTurn> = {},
): TelemetrySessionTurn {
  return {
    seq,
    occurred_at: "2026-06-02T12:00:00Z",
    speaker: "human",
    text,
    assistant_text: null,
    ...extra,
  };
}

const searchHit = (seq: number): SessionEventSearchResponse["hits"][number] => ({
  event_id: `event-${seq}`,
  seq,
  type: "assistant_message",
  occurred_at: "2026-06-02T12:01:00Z",
  snippet: "needle in a haystack",
  snippet_offset: 0,
});

describe("ConversationView", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    mockParamsId = "session-1";
    mockSearchParams = "";
    mockPathname = null;
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    vi.restoreAllMocks();
    mockSession();
    useTelemetrySessionTreeMock.mockReturnValue({
      data: undefined,
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as unknown as ReturnType<typeof useTelemetrySessionTree>);
    useTelemetrySessionBranchesMock.mockReturnValue({
      data: undefined,
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as unknown as ReturnType<typeof useTelemetrySessionBranches>);
    mockSessionSearch(undefined);
    mockTurns([]);
    mockEventPayload({});
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
  });

  async function render(props: Record<string, unknown> = {}) {
    await act(async () => {
      root.render(
        <ConversationView sessionId="session-1" viewportHeight={4000} {...props} />,
      );
    });
  }

  const testIds = (id: string) =>
    Array.from(container.querySelectorAll(`[data-testid='${id}']`));

  /** Any button a reader would read as "Load more", however it got there. */
  const loadMoreButtons = () =>
    Array.from(container.querySelectorAll("button")).filter(
      (node) => node.textContent?.trim() === "Load more",
    );

  function click(element: Element | null | undefined) {
    return act(async () => {
      element?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
  }

  async function expandWalls() {
    const buttons = Array.from(
      container.querySelectorAll(
        "[data-testid='conversation-tool-wall'] > button[aria-expanded='false']",
      ),
    );
    for (const button of buttons) await click(button);
  }

  /**
   * Type into the session search field and let the debounce elapse — the
   * panel is an unindexed whole-session scan, so it deliberately lags the
   * keystroke and nothing renders before the window closes.
   */
  async function typeSearch(value: string) {
    const input = container.querySelector(
      "[data-testid='transcripts-conversation-search']",
    ) as HTMLInputElement | null;
    expect(input).toBeTruthy();
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(input, value);
      input?.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, SEARCH_DEBOUNCE_MS + 20));
    });
  }

  it("renders each turn's prompt and its tool cards in order", async () => {
    mockEvents({ events: threeTurns() });
    await render();

    const prompts = testIds("conversation-prompt-card");
    expect(prompts).toHaveLength(3);
    expect(prompts.map((node) => node.textContent)).toEqual([
      expect.stringContaining("Prompt number 1"),
      expect.stringContaining("Prompt number 2"),
      expect.stringContaining("Prompt number 3"),
    ]);
    // Tool calls are one collapsed wall per turn until the reader opens them.
    expect(testIds("conversation-tool-wall")).toHaveLength(3);
    expect(testIds("conversation-tool-card")).toHaveLength(0);

    // Order is the reading contract: prompt, then the work it caused.
    const list = container.querySelector("[data-testid='transcripts-conversation-list']");
    const kinds = Array.from(list?.querySelectorAll("[data-row-kind]") ?? []).map((node) =>
      node.getAttribute("data-row-kind"),
    );
    expect(kinds).toEqual(["prompt", "wall", "prompt", "wall", "prompt", "wall"]);

    await expandWalls();
    expect(testIds("conversation-tool-card")).toHaveLength(3);
  });

  /*
   * What a reader actually SEES, asserted as text.
   *
   * Counting `data-testid` occurrences is what let four runtime regressions
   * ship behind a green suite: every marker rendering the literal word
   * "event", every tool card reading as a bare verb, and "Thought for NaNs".
   * Each one keeps the testid and loses the content.
   */
  it("renders what each row says, not just how many rows there are", async () => {
    mockEvents({
      events: [
        prompt(1, "run the tests"),
        event(2, "assistant_message", {
          blocks: [
            { type: "thinking", text: "weighing two migrations" },
            { type: "text", text: "Reading the entry point first." },
            {
              type: "tool_use",
              id: "toolu_1",
              name: "Read",
              input_summary: "file_path=src/neura/main.py",
            },
          ],
        }),
        event(3, "user_message", {
          blocks: [{ type: "tool_result", tool_use_id: "toolu_1", text: "ok" }],
        }),
        event(4, "system", { type: "compact_boundary" }),
      ],
    });
    await render();
    await expandWalls();

    const text = container.textContent ?? "";
    // The headline deliverable: the card names the file, not just the verb.
    expect(text).toContain("Read src/neura/main.py");
    // A marker says what happened, in the builder's words.
    expect(text.toLowerCase()).toContain("context compacted");
    // No duration on the event means "Thinking", never "Thought for NaNs".
    expect(text).toContain("Thinking");
    expect(text).not.toContain("NaN");
    // ...and nothing anywhere degraded to the placeholder word.
    expect(testIds("conversation-marker").map((node) => node.textContent)).not.toContain(
      "event",
    );
  });

  /*
   * What a rewind disclosure is FOR: "what was tried before this was undone".
   * It used to answer with `#28 assistant message` / `#30 tool result` — the
   * event types, which is the one thing the reader already knew.
   */
  it("expands a rewound run into the work that was tried, not a list of event types", async () => {
    const abandoned = (seq: number, type: string, payload: Record<string, unknown>) =>
      event(seq, type, payload, {
        branch: "abandoned",
        fork_id: "fork-1",
      } as Partial<TelemetryEvent>);

    mockEvents({
      events: [
        prompt(1, "bound the retry"),
        abandoned(2, "assistant_message", {
          blocks: [{ type: "text", text: "Editing the handler." }],
        }),
        abandoned(3, "assistant_message", {
          blocks: [
            { type: "tool_use", id: "t1", name: "Edit", input_summary: "file_path=webhooks.py" },
          ],
        }),
        abandoned(4, "user_message", {
          blocks: [{ type: "tool_result", tool_use_id: "t1", text: "applied" }],
        }),
        event(5, "assistant_message", { blocks: [{ type: "text", text: "the kept answer" }] }),
      ],
    });
    await render();

    const group = container.querySelector("[data-testid='conversation-rewind-group']");
    expect(group).toBeTruthy();
    // The label is the contract the Events view and the e2e spec share.
    expect(group?.textContent).toContain("undone by a rewind");
    await click(group?.querySelector("button"));

    const expanded = container.querySelector("[data-testid='conversation-rewind-group']");
    expect(
      expanded?.querySelectorAll("[data-testid='conversation-tool-card']").length,
    ).toBeGreaterThan(0);
    expect(
      expanded?.querySelectorAll("[data-testid='conversation-text-block']").length,
    ).toBeGreaterThan(0);
    const text = expanded?.textContent ?? "";
    expect(text).toContain("Editing the handler.");
    expect(text).not.toMatch(/assistant[_ ]message/i);
    expect(text).not.toMatch(/tool[_ ]result/i);
    // Dimmed, so nobody reads undone work as work that happened.
    const body = expanded?.querySelector("[data-testid='conversation-rewind-body']");
    expect(body?.className).toContain("opacity-60");
  });

  /*
   * The disclosure renders blocks the FULL builder produced, so an abandoned
   * run carries plumbing markers like any other stretch of conversation — and
   * every real rewound branch is mostly `token_usage`/`session_meta`.
   * Rendered raw, the toggle the reader set silently did not apply inside the
   * disclosure, and the markers came back un-merged as a run of bare `System`
   * lines: the plumbing contract broken and the merged-marker fix undone, in
   * one place.
   */
  it("applies the plumbing toggle and the marker merge inside a rewind too", async () => {
    const abandoned = (seq: number, type: string, payload: Record<string, unknown>) =>
      event(seq, type, payload, {
        branch: "abandoned",
        fork_id: "fork-1",
      } as Partial<TelemetryEvent>);

    mockEvents({
      events: [
        prompt(1, "bound the retry"),
        abandoned(2, "assistant_message", {
          blocks: [{ type: "text", text: "Editing the handler." }],
        }),
        // `message`, not `text`: under `_summary` a bare `text` payload is a
        // TEXT block, and these have to arrive as the system markers a real
        // rewound branch is full of.
        abandoned(3, "token_usage", { message: "in 120 out 40" }),
        abandoned(4, "session_meta", { message: "model switched" }),
        abandoned(5, "token_usage", { message: "in 200 out 90" }),
        event(6, "assistant_message", { blocks: [{ type: "text", text: "the kept answer" }] }),
      ],
    });
    await render();

    const openGroup = async () => {
      const group = container.querySelector("[data-testid='conversation-rewind-group']");
      await click(group?.querySelector("button"));
      return container.querySelector("[data-testid='conversation-rewind-body']");
    };

    const hidden = await openGroup();
    expect(hidden?.textContent).toContain("Editing the handler.");
    expect(hidden?.querySelectorAll("[data-testid='conversation-marker']")).toHaveLength(0);

    await click(container.querySelector("[data-testid='transcripts-show-plumbing']"));

    const shown = container.querySelector("[data-testid='conversation-rewind-body']");
    const markers = shown?.querySelectorAll("[data-testid='conversation-marker']") ?? [];
    // Three consecutive system markers, merged into one counted row — not
    // three rows each reading `System`.
    expect(markers).toHaveLength(1);
    expect(markers[0]?.textContent).toContain("(3)");
  });

  /*
   * Marker rows live in a virtualized list, so a row the reader scrolls past
   * is UNMOUNTED. State kept inside `InlineMarker` was state they lost by
   * opening a payload, scrolling down to compare it with something later, and
   * scrolling back — which is exactly why `expandedRewinds` was lifted.
   */
  it("keeps a marker disclosure open across a remount of its row", async () => {
    mockEvents({
      events: [
        prompt(1, "why did that stop"),
        event(2, "system_message", { message: "hook denied the write" }),
        event(3, "assistant_message", { blocks: [{ type: "text", text: "retrying" }] }),
      ],
    });
    await render();
    await click(container.querySelector("[data-testid='transcripts-show-plumbing']"));
    await expandWalls();

    const marker = () => container.querySelector("[data-testid='conversation-marker'] button");
    const plumbing = () => container.querySelector("[data-testid='transcripts-show-plumbing']");
    await click(marker());
    expect(marker()?.getAttribute("aria-expanded")).toBe("true");

    /*
     * Take the row out of the list and put it back — the same React
     * unmount/remount the virtualizer performs when the reader scrolls a row
     * out of the window and back, without depending on the virtualizer's
     * measurement timing. With the open flag inside `InlineMarker` the
     * disclosure comes back closed and the payload has to be reopened.
     */
    await click(plumbing());
    expect(marker()).toBeNull();
    await click(plumbing());

    expect(marker()?.getAttribute("aria-expanded")).toBe("true");
  });

  describe("content the summary payload clipped", () => {
    const clipped = (seq: number) =>
      event(seq, "assistant_message", {
        _summary: true,
        blocks: [{ type: "text", text: "the first 500 chars", truncated: true }],
      });

    it("says the block was clipped and offers the rest", async () => {
      mockEvents({ events: [prompt(1, "explain the handler"), clipped(2)] });
      await render();

      const notice = container.querySelector("[data-testid='conversation-text-truncated']");
      expect(notice?.textContent).toContain("Truncated by the summary payload");
      expect(notice?.querySelector("button")?.textContent).toBe("Show the full text");
    });

    it("shows the full text once the full payload arrives", async () => {
      mockEvents({ events: [prompt(1, "explain the handler"), clipped(2)] });
      await render();
      // The same event in FULL mode — no `_summary`, the raw message shape.
      mockEventPayload({
        event: {
          ...event(2, "assistant_message", {}),
          payload_mode: "full",
          payload: {
            message: {
              role: "assistant",
              content: [{ type: "text", text: "the first 500 chars and then the rest of it" }],
            },
          },
        } as TelemetryEvent,
      });
      await click(
        container
          .querySelector("[data-testid='conversation-text-truncated']")
          ?.querySelector("button"),
      );

      expect(container.textContent).toContain("and then the rest of it");
      expect(container.querySelector("[data-testid='conversation-text-truncated']")).toBeNull();
    });

    it("retries a FAILED full-payload fetch through mutate", async () => {
      // `setRequested(true)` when it is already true leaves the SWR key
      // unchanged, so "Try again" issued no request at all.
      const mutate = vi.fn();
      mockEvents({ events: [prompt(1, "explain the handler"), clipped(2)] });
      await render();
      mockEventPayload({ error: { message: "boom" }, mutate });
      await click(
        container
          .querySelector("[data-testid='conversation-text-truncated']")
          ?.querySelector("button"),
      );

      const retry = container
        .querySelector("[data-testid='conversation-text-truncated']")
        ?.querySelector("button");
      expect(retry?.textContent).toBe("Try again");
      await click(retry);
      expect(mutate).toHaveBeenCalled();
    });
  });

  it("keeps a BOUNDED viewport below md so paging cannot run away", async () => {
    /*
     * The dashboard shell is `min-h-dvh` with `md:h-dvh md:overflow-hidden`,
     * so below `md` the DOCUMENT scrolls and nothing above this has a
     * resolved height. With `h-full` alone the list's `overflow-auto` never
     * became a scrollport, the virtualizer measured the ever-growing list as
     * its own viewport, and its last mounted row sat permanently past the
     * paging threshold — page after page fetched with the reader never
     * touching the screen.
     *
     * jsdom computes no layout, so this pins the CONTRACT: the same definite
     * calc at every width. `md:h-full` is a percentage of a stretched flex
     * main, which does not resolve, and the virtualizer then paints nothing.
     */
    mockEvents({ events: [prompt(1, "hello")] });
    await render();

    const root = container.querySelector("[data-testid='transcripts-conversation']");
    const classes = root?.getAttribute("class") ?? "";
    expect(classes).not.toContain("md:h-full");
    expect(classes).toMatch(/\bh-\[calc\(100dvh-[^\]]+\)\]/);
  });

  it("retries a FAILED full-DIFF fetch through mutate", async () => {
    // The notice the reviewer named: `setRequested(true)` on an already-set
    // flag left the SWR key unchanged, so "Try again" did nothing at all and
    // the only way out was a page reload.
    const mutate = vi.fn();
    mockEvents({
      events: [
        prompt(1, "edit the handler"),
        event(2, "assistant_message", {
          blocks: [
            {
              type: "tool_use",
              id: "t1",
              name: "Edit",
              input_summary: "file_path=a.py lines_added=12 lines_removed=3",
            },
          ],
        }),
      ],
    });
    await render();
    await expandWalls();
    await click(container.querySelector("[data-testid='conversation-tool-card'] button"));

    const notice = () => container.querySelector("[data-testid='conversation-diff-missing']");
    expect(notice()?.querySelector("button")?.textContent).toBe("View full diff");
    mockEventPayload({ error: { message: "boom" }, mutate });
    await click(notice()?.querySelector("button"));

    const retry = notice()?.querySelector("button");
    expect(retry?.textContent).toBe("Try again");
    await click(retry);
    expect(mutate).toHaveBeenCalled();
  });

  it("goes back to the START, not back to the ?seq= window", async () => {
    // A `?seq=` the loaded page does not contain makes the loader fetch a
    // window around it, which is what raises the "Showing events around #N"
    // banner. Clearing `jump` alone re-activated the still-set `initialSeq`,
    // so the banner came straight back and the view reloaded the same
    // deep-link window "Back to start" had just left.
    mockEvents({ events: [prompt(1, "the top of the session")] });
    const handle = React.createRef<import("./conversation-view").ConversationViewHandle>();
    await render({ initialSeq: 900, handleRef: handle });

    const anchor = () => container.querySelector("[data-testid='transcripts-window-anchor']");
    expect(anchor()).toBeTruthy();

    // Jump on from the deep link, the way a search hit does: the fetch guard
    // now holds THAT ask, so nothing stops the stale `?seq=` from being
    // honoured all over again once the jump is cleared.
    await act(async () => handle.current?.scrollToSeq(1500));

    await click(container.querySelector("[data-testid='transcripts-window-anchor-reset']"));
    await act(async () => {});
    expect(anchor()).toBeNull();
  });

  /*
   * The harness writes the boundary and the summary that replaced the
   * transcript as two events. Rendered literally that was: a rule, the
   * boundary line as assistant prose, a SECOND rule, then the summary as
   * assistant prose — the agent apparently narrating its own context window.
   */
  it("draws one compaction rule and keeps the summary behind it", async () => {
    mockEvents({
      events: [
        prompt(1, "long session"),
        event(2, "system_message", {
          type: "system",
          subtype: "compact_boundary",
          blocks: [{ type: "text", text: "Context compacted at 92% of the window." }],
        }),
        event(3, "user_message", {
          isCompactSummary: true,
          blocks: [{ type: "text", text: "Summary of the session so far: a bounded retry." }],
        }),
      ],
    });
    await render();

    const dividers = testIds("conversation-marker").filter(
      (node) => node.getAttribute("data-variant") === "compaction",
    );
    expect(dividers).toHaveLength(1);
    // Never a count: the window was compacted once, not twice.
    expect(dividers[0].textContent).toBe("Context compacted");
    // The summary is not loose assistant prose on the page...
    expect(container.textContent).not.toContain("Summary of the session so far");

    const pill = dividers[0].querySelector("button");
    expect(pill?.getAttribute("aria-expanded")).toBe("false");
    await click(pill);
    // ...it is behind the rule that explains it.
    expect(
      container
        .querySelector("[data-testid='conversation-marker'][data-variant='compaction']")
        ?.textContent,
    ).toContain("Summary of the session so far");
  });

  it("is a reading surface, not a picker", async () => {
    mockEvents({ events: threeTurns() });
    await render();

    const list = container.querySelector("[data-testid='transcripts-conversation-list']");
    expect(list?.getAttribute("role")).toBe("log");
    expect(list?.getAttribute("aria-label")).toBe("Conversation");
    expect((list as HTMLElement).tabIndex).toBe(0);
    // `EventListVirtual`'s listbox semantics would be wrong over prose.
    expect(container.querySelectorAll("[role='option']")).toHaveLength(0);
  });

  it("reveals hidden plumbing without changing the turn count or re-folding", async () => {
    const buildSpy = vi.spyOn(model, "buildConversation");
    const events = [
      ...threeTurns(),
      // Pure structure: no blocks, so the builder emits a plumbing marker
      // rather than prose.
      event(40, "session_meta", {}),
      event(41, "token_usage", {}),
    ];
    mockEvents({ events });
    await render();

    const buildsBefore = buildSpy.mock.calls.length;
    expect(buildsBefore).toBeGreaterThan(0);
    const toggle = container.querySelector("[data-testid='transcripts-show-plumbing']");
    expect(toggle?.textContent).toBe("Show plumbing (2)");
    expect(toggle?.querySelector(".md\\:hidden")).toBeNull();
    expect(toggle?.className).toContain("border-foreground/70");
    expect(toggle?.className).toContain("h-11");
    expect(toggle?.className).toContain("md:h-8");
    const lens = container.querySelector("[data-testid='transcripts-reading-lens']");
    expect(lens?.className).toContain("border-foreground/70");
    expect(lens?.className).toContain("w-fit");
    expect(lens?.className).not.toContain("w-full");
    expect(lens?.parentElement?.className).toContain("gap-2");
    expect(
      container.querySelector("[data-testid='conversation-view-toggle']")?.className,
    ).toContain("h-11");
    expect(
      container.querySelector("[data-testid='transcripts-find-bar']")?.className,
    ).toContain("mb-2");
    expect(lens?.contains(toggle)).toBe(false);
    const human = container.querySelector("[data-testid='transcripts-reading-lens-human']");
    const count = human?.querySelector("span");
    expect(count?.textContent).toMatch(/\d/);
    expect(count?.className ?? "").not.toContain("hidden");
    const markersBefore = testIds("conversation-marker").length;

    await click(toggle);
    await expandWalls();

    expect(testIds("conversation-prompt-card")).toHaveLength(3);
    // The two plumbing events are consecutive `system` markers, which the
    // flattener folds into ONE row — four identical lines say nothing four
    // times. The row says how many it stands for.
    expect(testIds("conversation-marker").length).toBe(markersBefore + 1);
    expect(testIds("conversation-marker").at(-1)?.textContent).toMatch(/System \(2\)/);
    expect(
      container.querySelector("[data-testid='transcripts-show-plumbing']")?.textContent,
    ).toContain("Hide plumbing (2)");
    // Flattening is cheap, folding is not: the toggle must not re-run it.
    expect(buildSpy.mock.calls.length).toBe(buildsBefore);
  });

  /*
   * Paging used to be a button. It is now a property of reading to the end —
   * what this still pins is the part that was always the risk: that the page
   * retained in the accumulator is not ALSO re-appended from `data`.
   */
  it("pages forward on reaching the end and appends without duplicating", async () => {
    const first = threeTurns();
    mockEvents({ events: first, next_after_seq: 21 });
    await render();

    expect(testIds("conversation-prompt-card")).toHaveLength(3);
    // Six rows in a 4000px viewport: the whole list is the end of the list,
    // so the watermark moved without anyone clicking anything.
    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith(
      "session-1",
      expect.objectContaining({ afterSeq: 21 }),
    );

    // The next page is what the hook returns once the watermark moves.
    const second = [prompt(31, "Prompt number 4"), toolCall(32, "call-3", "Read")];
    mockEvents({ events: second, next_after_seq: null });
    await render();

    const prompts = testIds("conversation-prompt-card");
    expect(prompts).toHaveLength(4);
    expect(prompts[3].textContent).toContain("Prompt number 4");
    // The page that was retained is not also re-appended from `data`.
    expect(testIds("conversation-tool-wall")).toHaveLength(4);
    expect(loadMoreButtons()).toHaveLength(0);
  });

  /*
   * The scroll-driven pager's one hard contract: ONE request per page. The
   * effect that fires it re-runs on every render that leaves the window
   * parked at the end, and `loadMore` being a no-op past the watermark is not
   * protection — it is still a state write per render while the reader sits
   * at the bottom.
   */
  it("asks for the next page once when the end comes into view, and not again", async () => {
    const events: TelemetryEvent[] = [];
    for (let i = 0; i < 125; i += 1) {
      events.push(prompt(i * 2 + 1, `Prompt ${i}`));
      events.push(toolCall(i * 2 + 2, `call-${i}`, "Bash"));
    }
    mockEvents({ events, next_after_seq: 999 });
    // Tall enough to mount all 250 rows, so the last index is past
    // `rows.length - 20` from the first paint.
    await render({ viewportHeight: 40000 });

    const pageRequests = () =>
      useTelemetryEventsMock.mock.calls.filter((call) => call[1]?.afterSeq === 999);
    expect(pageRequests().length).toBeGreaterThan(0);
    const distinctWindows = new Set(
      useTelemetryEventsMock.mock.calls.map((call) => call[1]?.afterSeq),
    );

    // Re-renders with the same rows must not move the watermark again...
    await render({ viewportHeight: 40000 });
    await render({ viewportHeight: 40000 });
    expect(
      new Set(useTelemetryEventsMock.mock.calls.map((call) => call[1]?.afterSeq)),
    ).toEqual(distinctWindows);
    // ...and must not re-push the in-flight page into the accumulator, which
    // is what a re-firing effect actually costs: the same 125 turns, twice.
    expect(testIds("conversation-prompt-card")).toHaveLength(125);
  });

  /*
   * ...and the same contract at the level that actually owns it. Asserted on
   * `ConversationList` directly because the call count is the subject here:
   * through the view, `loadMore` is a no-op past the watermark, which hides a
   * re-firing effect behind a correct-looking result.
   */
  it("fires onReachEnd exactly once per page of rows", async () => {
    const events: TelemetryEvent[] = [];
    for (let i = 0; i < 125; i += 1) {
      events.push(prompt(i * 2 + 1, `Prompt ${i}`));
      events.push(toolCall(i * 2 + 2, `call-${i}`, "Bash"));
    }
    const { rows } = model.flattenConversation(
      model.buildConversation(events, { tool: "claude", groupRewinds: false }),
      { showPlumbing: false },
    );
    expect(rows.length).toBe(250);

    const onReachEnd = vi.fn();
    const paint = async (visible: typeof rows) => {
      await act(async () => {
        root.render(
          <ConversationList
            rows={visible}
            renderRow={(row) => <div>{row.kind}</div>}
            // A FRESH identity every paint, as the view really gives it:
            // `loadMore` closes over the SWR page object, which is new on
            // every revalidation. An effect keyed on the callback alone
            // re-fires for each of those.
            onReachEnd={() => onReachEnd()}
            viewportHeight={40000}
            data-testid="list-under-test"
          />,
        );
      });
    };

    // The whole list is mounted, so the last index is past
    // `rows.length - END_THRESHOLD` from the first paint.
    await paint(rows);
    expect(onReachEnd).toHaveBeenCalledTimes(1);

    // Re-renders that change nothing are not a new page.
    await paint(rows);
    await paint(rows);
    expect(onReachEnd).toHaveBeenCalledTimes(1);

    // A page that landed is: the count moved, so the next end earns one more.
    await paint([...rows, ...rows.slice(0, 10)]);
    expect(onReachEnd).toHaveBeenCalledTimes(2);
  });

  /*
   * The once-per-page guard records a row COUNT, and a count can come back.
   * "Back to start" restores the cached first page byte for byte, so the list
   * returns to a length the guard has already recorded and the next auto-page
   * is blocked for good — and with `onReachEnd` never firing, the stall timer
   * is never armed either, so not even the manual fallback appears. The rest
   * of the session becomes unreachable without a full reload.
   */
  it("re-arms paging when the row list is replaced rather than appended to", async () => {
    const events: TelemetryEvent[] = [];
    for (let i = 0; i < 125; i += 1) {
      events.push(prompt(i * 2 + 1, `Prompt ${i}`));
      events.push(toolCall(i * 2 + 2, `call-${i}`, "Bash"));
    }
    const { rows } = model.flattenConversation(
      model.buildConversation(events, { tool: "claude", groupRewinds: false }),
      { showPlumbing: false },
    );

    const onReachEnd = vi.fn();
    const paint = async (visible: typeof rows, pagingToken: number | null) => {
      await act(async () => {
        root.render(
          <ConversationList
            rows={visible}
            renderRow={(row) => <div>{row.kind}</div>}
            onReachEnd={() => onReachEnd()}
            pagingToken={pagingToken}
            viewportHeight={40000}
            data-testid="list-under-test"
          />,
        );
      });
    };

    // Page 1, read to the bottom: one page asked for, at this row count.
    await paint(rows, null);
    expect(onReachEnd).toHaveBeenCalledTimes(1);

    /*
     * A search hit outside the loaded window. `jumpTo` drops the accumulator
     * and refetches a window — the SAME `limit`, so the same number of rows
     * arrives, which is the whole trap: the count never moved, but every row
     * under it is a different one.
     */
    const window = rows.slice().reverse();
    expect(window).toHaveLength(rows.length);
    await paint(window, 90);
    expect(onReachEnd).toHaveBeenCalledTimes(2);

    // "Back to start" restores EXACTLY the rows page 1 already had.
    await paint(rows, null);
    expect(onReachEnd).toHaveBeenCalledTimes(3);
  });

  it("leaves the middle of a long list alone", async () => {
    const events: TelemetryEvent[] = [];
    for (let i = 0; i < 125; i += 1) {
      events.push(prompt(i * 2 + 1, `Prompt ${i}`));
      events.push(toolCall(i * 2 + 2, `call-${i}`, "Bash"));
    }
    const { rows } = model.flattenConversation(
      model.buildConversation(events, { tool: "claude", groupRewinds: false }),
      { showPlumbing: false },
    );

    const onReachEnd = vi.fn();
    await act(async () => {
      root.render(
        <ConversationList
          rows={rows}
          renderRow={(row) => <div>{row.kind}</div>}
          onReachEnd={onReachEnd}
          viewportHeight={400}
          data-testid="list-under-test"
        />,
      );
    });
    // Parked at the top of 250 rows: nothing about that is "the end".
    expect(onReachEnd).not.toHaveBeenCalled();
  });

  it("offers no Load more button on the happy path", async () => {
    mockEvents({ events: threeTurns(), next_after_seq: 21 });
    await render();

    // Asserted on the DOM, not on the source: the button is gone because
    // nothing renders it, not because a string moved.
    expect(loadMoreButtons()).toHaveLength(0);
    expect(testIds("transcripts-conversation-load-more-fallback")).toHaveLength(0);
  });

  /*
   * The fallback's whole reason to exist: a reader parked at the end of page
   * one whose automatic request changed nothing. Without it they are stuck
   * with no way forward and nothing to click.
   */
  it("brings Load more back when a page request changes nothing", async () => {
    // The hook keeps answering with the same page, so the row count never
    // moves and the request stays pending.
    mockEvents({ events: threeTurns(), next_after_seq: 21 });
    await render();
    expect(loadMoreButtons()).toHaveLength(0);

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, PAGE_STALL_MS + 50));
    });

    const fallback = testIds("transcripts-conversation-load-more-fallback");
    expect(fallback).toHaveLength(1);
    expect(fallback[0].textContent).toBe("Load more");
  });

  /*
   * A page that merely takes longer than the stall window is NOT a stall, and
   * the fallback is a lie there. `useTelemetryEvents` has no
   * `keepPreviousData`, so `data` is undefined for the whole duration of a
   * fetch and the row count cannot move; `loadMore` begins `if (!data) return`
   * for the same duration. Shown then, the button appears under the reader's
   * cursor, does nothing at all when clicked, and vanishes when the page
   * lands on its own — the one affordance the fallback exists to provide,
   * dead exactly when it is offered.
   */
  it("holds the Load more fallback back while a page is still in flight", async () => {
    mockEvents({ events: threeTurns(), next_after_seq: 21 }, { isLoading: true });
    await render();

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, PAGE_STALL_MS + 50));
    });

    expect(testIds("transcripts-conversation-load-more-fallback")).toHaveLength(0);
  });

  it("stamps every row with the seq it stands for", async () => {
    mockEvents({ events: threeTurns() });
    await render();

    const rows = Array.from(
      container.querySelectorAll("[data-testid='transcripts-conversation-list'] [data-row-kind]"),
    );
    expect(rows.length).toBeGreaterThan(0);
    const seqs = rows.map((node) => node.getAttribute("data-seq"));
    expect(seqs.every((seq) => seq !== null && seq !== "")).toBe(true);
    // Turn 1: the prompt at #1, then the tool call it caused at #2.
    expect(seqs.slice(0, 2)).toEqual(["1", "2"]);
  });

  /*
   * Linking a spawn to the child session it started, with no id to join on.
   * The match is by time and it is deliberately narrow — a wrong link drops
   * the reader into a different agent's transcript with no hint that it was a
   * guess, which is strictly worse than no link at all.
   */
  describe("subagent → child session", () => {
    const spawn = (seq: number, occurredAt: string) =>
      event(
        seq,
        "subagent_spawn",
        { subagent_type: "reviewer", description: "review the diff" },
        { occurred_at: occurredAt },
      );

    function mockChildren(
      children: { id: string; nick: string; startedAt: string; lastEventAt?: string }[],
    ) {
      useTelemetrySessionTreeMock.mockReturnValue({
        data: {
          session: { id: "session-1" },
          ancestors: [],
          children: children.map((child) => ({
            session: {
              id: child.id,
              nick: child.nick,
              tool: "claude",
              kind: "spawned_subagent",
              started_at: child.startedAt,
              last_event_at: child.lastEventAt ?? child.startedAt,
            },
          })),
        },
        error: undefined,
        isLoading: false,
        isValidating: false,
        mutate: vi.fn(),
      } as unknown as ReturnType<typeof useTelemetrySessionTree>);
    }

    async function subagentCardLinks() {
      const card = container.querySelector("[data-testid='conversation-subagent-card']");
      expect(card).toBeTruthy();
      // The footer lives inside the card's disclosure.
      await click(card?.querySelector("button"));
      return Array.from(
        container
          .querySelector("[data-testid='conversation-subagent-card']")
          ?.querySelectorAll("a[href^='/transcripts/agents/']") ?? [],
      );
    }

    it("links a spawn to the child whose nick IS its agent type", async () => {
      mockEvents({
        events: [prompt(1, "delegate the review"), spawn(2, "2026-06-02T12:00:00Z")],
      });
      mockChildren([{ id: "child-1", nick: "reviewer", startedAt: "2026-06-02T12:00:02Z" }]);
      await render();

      const links = await subagentCardLinks();
      expect(links).toHaveLength(1);
      expect(links[0].getAttribute("href")).toBe("/transcripts/agents/child-1");
      // A name match is a join, not a guess — it must not be hedged.
      expect(links[0].textContent).toContain("Open subagent transcript");
      expect(links[0].getAttribute("data-inferred")).toBeNull();
    });

    it("links nothing when no name matches and the child is outside the window", async () => {
      mockEvents({
        events: [prompt(1, "delegate the review"), spawn(2, "2026-06-02T12:00:00Z")],
      });
      mockChildren([{ id: "child-1", nick: "unrelated", startedAt: "2026-06-02T12:10:00Z" }]);
      await render();

      expect(await subagentCardLinks()).toHaveLength(0);
    });

    it("marks a time-matched link as a guess", async () => {
      mockEvents({
        events: [prompt(1, "delegate the review"), spawn(2, "2026-06-02T12:00:00Z")],
      });
      // No name in common: the only evidence left is that it started next.
      mockChildren([{ id: "child-1", nick: "somebody-else", startedAt: "2026-06-02T12:00:02Z" }]);
      await render();

      const links = await subagentCardLinks();
      expect(links).toHaveLength(1);
      expect(links[0].getAttribute("data-inferred")).toBe("true");
      expect(links[0].textContent).toContain("likely");
    });
  });

  it("offers a retry that revalidates when the events request fails", async () => {
    const mutate = vi.fn();
    mockEvents(
      { events: [] },
      { error: Object.assign(new Error("upstream exploded"), { status: 502 }), mutate },
    );
    await render();

    const retry = container.querySelector("[data-testid='transcripts-events-error-retry']");
    expect(container.textContent).toContain("upstream exploded");
    await click(retry);
    expect(mutate).toHaveBeenCalled();
  });

  it("offers a retry when the session request fails", async () => {
    const retrySession = vi.fn();
    useTelemetrySessionMock.mockReturnValue({
      data: undefined,
      error: Object.assign(new Error("session lookup failed"), { status: 500 }),
      isLoading: false,
      isValidating: false,
      mutate: retrySession,
    } as unknown as ReturnType<typeof useTelemetrySession>);
    mockEvents({ events: [] });
    await render();

    const banner = container.querySelector("[data-testid='transcripts-session-error']");
    expect(banner?.textContent).toContain("session lookup failed");
    await click(
      container.querySelector("[data-testid='transcripts-session-error-retry']"),
    );
    expect(retrySession).toHaveBeenCalled();
  });

  it("says so when the session has no events", async () => {
    mockEvents({ events: [] });
    await render();
    expect(container.textContent).toContain("No events recorded yet.");
  });

  it("renders repo, branch, tool and duration in the header, and links to the Events view", async () => {
    mockEvents({ events: threeTurns() });
    await render();

    const header = container.querySelector("[data-testid='conversation-session-header']");
    expect(header).toBeTruthy();
    expect(
      header?.querySelector("[data-testid='conversation-header-repo']")?.textContent,
    ).toBe("abhirupghosh/neura");
    expect(
      header?.querySelector("[data-testid='conversation-header-branch']")?.textContent,
    ).toContain("feat/reader");
    expect(
      header?.querySelector("[data-testid='tool-mark']")?.getAttribute("alt"),
    ).toBe("Claude");
    const toolName = header?.querySelector("[data-testid='conversation-header-tool-name']");
    expect(toolName?.textContent).toBe("Claude");
    expect(toolName?.className.split(/\s+/) ?? []).not.toContain("sm:hidden");
    // last_event_at − started_at = 1h 12m.
    expect(
      header?.querySelector("[data-testid='conversation-header-duration']")?.textContent,
    ).toBe("1h 12m");

    const events = Array.from(
      header?.querySelectorAll("[data-testid='conversation-view-toggle'] a") ?? [],
    ).find((node) => node.textContent === "Events");
    expect(events?.getAttribute("href")).toBe("/transcripts/session-1?view=events");
  });

  it("keeps the agents route and the ?seq= deep link when switching views", async () => {
    // `/transcripts/agents/[id]` re-exports this page and is where the
    // child-session chips point; a hard-coded `/transcripts/[id]` toggle
    // silently drops the reader off it, breadcrumb chrome and all.
    mockPathname = "/transcripts/agents/session-1";
    mockSearchParams = "seq=900";
    mockEvents({ events: threeTurns() });
    await render();

    const links = Array.from(
      container.querySelectorAll("[data-testid='conversation-view-toggle'] a"),
    );
    expect(
      links.find((node) => node.textContent === "Events")?.getAttribute("href"),
    ).toBe("/transcripts/agents/session-1?view=events&seq=900");
    expect(
      links.find((node) => node.textContent === "Conversation")?.getAttribute("href"),
    ).toBe("/transcripts/agents/session-1?seq=900");
    // The `next/link` mock forwards only `href`/`className`, so the graph
    // link is found by its text rather than its testid.
    const graph = Array.from(container.querySelectorAll("a")).find((node) =>
      node.textContent?.includes("Graph"),
    );
    expect(graph?.getAttribute("href")).toBe("/transcripts/agents/session-1/graph");
  });

  it("seeds the search box from a ?q= deep link", async () => {
    // The cross-session message search on /transcripts links here carrying
    // the term. Dropped on arrival, the hit the reader clicked is discarded
    // with nothing said.
    mockEvents({ events: threeTurns() });
    mockSessionSearch({ hits: [searchHit(12)], next_after_seq: null, scan: "complete" });
    await render({ initialQuery: "migration" });

    const input = container.querySelector(
      "[data-testid='transcripts-conversation-search']",
    ) as HTMLInputElement;
    expect(input.value).toBe("migration");
    const find = container.querySelector("[data-testid='transcripts-find-bar']");
    expect(find).toBeTruthy();
    expect(find?.className).toContain("max-w-[72ch]");
    const lens = container.querySelector("[data-testid='transcripts-reading-lens']");
    const lensTokens = lens?.className.split(/\s+/) ?? [];
    expect(lensTokens).toContain("flex");
    expect(lensTokens).toContain("flex-nowrap");
    expect(lensTokens).not.toContain("grid");
    expect(lensTokens).not.toContain("grid-cols-3");
    expect(lensTokens).not.toContain("overflow-x-auto");
    expect(container.querySelector("[data-testid='transcripts-find-count']")?.textContent).toBe(
      "1/1",
    );
    expect(container.querySelector("[data-testid='transcripts-session-search-hit']")).toBeNull();
  });

  it("keeps the selected lens label on a darker orange and the find scope at least 32px", async () => {
    mockEvents({ events: threeTurns() });
    mockSessionSearch({ hits: [searchHit(12)], next_after_seq: null, scan: "complete" });
    await render({ initialQuery: "migration" });

    const all = container.querySelector("[data-testid='transcripts-reading-lens-all']");
    expect(all?.getAttribute("aria-pressed")).toBe("true");
    expect(all?.className).toContain("bg-accent");
    expect(all?.className).toContain("text-sidebar-accent-foreground");
    const scope = container.querySelector("[data-testid='transcripts-find-scope-all']");
    expect(scope?.className).toContain("min-h-8");
    expect(scope?.className).toContain("h-8");
  });

  it("shows child sessions only when the tree has any", async () => {
    mockEvents({ events: threeTurns() });
    await render();
    expect(testIds("conversation-header-children")).toHaveLength(0);

    useTelemetrySessionTreeMock.mockReturnValue({
      data: {
        session: { id: "session-1" },
        ancestors: [],
        children: [{ session: { id: "child-1", nick: "reviewer", tool: "claude" } }],
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as unknown as ReturnType<typeof useTelemetrySessionTree>);
    await render();

    const chips = container.querySelector("[data-testid='conversation-header-children']");
    expect(chips?.textContent).toContain("reviewer");
  });

  it("mounts only the rows near the viewport for a long session", async () => {
    const events: TelemetryEvent[] = [];
    for (let i = 0; i < 1000; i += 1) {
      events.push(prompt(i * 2 + 1, `Prompt ${i}`));
      events.push(toolCall(i * 2 + 2, `call-${i}`, "Bash"));
    }
    mockEvents({ events });
    await render({ viewportHeight: 600 });

    const rows = container.querySelectorAll("[data-row-kind]");
    expect(rows.length).toBeGreaterThan(0);
    // 2,000 rows, a 600px viewport and OVERSCAN=12 on each side: anything
    // near the full list means windowing is not happening.
    expect(rows.length).toBeLessThan(100);
  });

  it("offers a way out of a jumped-to window", async () => {
    mockEvents({ events: threeTurns() });
    const handle = React.createRef<import("./conversation-view").ConversationViewHandle>();
    await render({ handleRef: handle });

    expect(testIds("transcripts-window-anchor")).toHaveLength(0);
    // `scrollToSeq` is the imperative surface; it must not throw on a seq
    // that is not loaded.
    act(() => handle.current?.scrollToSeq(99999));
    act(() => handle.current?.scrollToSeq(1));
  });

  /*
   * `?seq=` and the search panel are two ways of naming the same thing: an
   * event somewhere in a session that may be 40k events long. What is pinned
   * here is the resolution order — scroll if the row is loaded, refetch a
   * window if it is not, and never refetch twice for the same seq.
   */
  describe("landing on a seq", () => {
    /** The window refetch `jumpTo` performs: a page anchored ~50 events back. */
    const windowCallsFor = (seq: number) =>
      useTelemetryEventsMock.mock.calls.filter(
        (call) => call[1]?.afterSeq === Math.max(-1, seq - 51),
      );

    /**
     * Every DISTINCT page the loader has asked for. The hook re-runs on every
     * render, so raw call counts grow whether or not anything refetched; what
     * a runaway `jumpTo` would actually produce is extra *windows*.
     */
    const requestedWindows = () =>
      new Set(useTelemetryEventsMock.mock.calls.map((call) => call[1]?.afterSeq));

    it("scrolls to and highlights the row holding a loaded ?seq=, without refetching", async () => {
      mockEvents({ events: threeTurns() });
      await render({ initialSeq: 12 });

      const highlighted = container.querySelector(
        "[data-testid='conversation-row-highlight']",
      );
      expect(highlighted).toBeTruthy();
      // seq 12 is turn 2's tool call, folded into that turn's wall.
      expect(highlighted?.querySelector("[data-testid='conversation-tool-wall']")).toBeTruthy();
      // Everything it needs was already in the browser.
      expect(windowCallsFor(12)).toHaveLength(0);
      expect(testIds("transcripts-window-anchor")).toHaveLength(0);
    });

    it("refetches a window once for a ?seq= past the loaded pages, and again only for a new seq", async () => {
      mockEvents({ events: threeTurns() });
      await render({ initialSeq: 999 });

      expect(windowCallsFor(999)).not.toHaveLength(0);
      expect(
        container.querySelector("[data-testid='transcripts-window-anchor']")?.textContent,
      ).toContain("Showing events around #999");

      // The refetch changes `events`, which re-runs the resolver. Without the
      // once-guard a seq that is not in the session at all keeps asking.
      const afterFirst = requestedWindows();
      expect(afterFirst.has(948)).toBe(true);
      await render({ initialSeq: 999 });
      await render({ initialSeq: 999 });
      expect(requestedWindows()).toEqual(afterFirst);

      // A new URL seq is a new target, and does earn a second window.
      await render({ initialSeq: 500 });
      expect(windowCallsFor(500)).not.toHaveLength(0);
    });

    it("re-fetches the same seq after Back to start dropped its window", async () => {
      // The guard is on the ASK, `(seq, nonce)`, not the bare seq. Guarded
      // on the seq alone, a hit followed once could never be followed again:
      // the window that held it was dropped, but the guard still said
      // "already fetched", so the hit was silently dead.
      mockEvents({ events: threeTurns() });
      const handle = React.createRef<import("./conversation-view").ConversationViewHandle>();
      await render({ handleRef: handle });

      await act(async () => handle.current?.scrollToSeq(999));
      expect(testIds("transcripts-window-anchor")).toHaveLength(1);

      await click(container.querySelector("[data-testid='transcripts-window-anchor-reset']"));
      expect(testIds("transcripts-window-anchor")).toHaveLength(0);

      await act(async () => handle.current?.scrollToSeq(999));
      expect(
        container.querySelector("[data-testid='transcripts-window-anchor']")?.textContent,
      ).toContain("Showing events around #999");
    });

    it("jumps to a search hit that is already loaded without re-fetching", async () => {
      mockEvents({ events: threeTurns() });
      mockSessionSearch({ hits: [searchHit(12)], next_after_seq: null, scan: "complete" });
      await render();

      await typeSearch("needle");
      expect(container.querySelector("[data-testid='transcripts-session-search-hit']")).toBeNull();
      expect(container.querySelector("[data-testid='transcripts-find-count']")?.textContent).toBe(
        "1/1",
      );

      const highlighted = container.querySelector(
        "[data-testid='conversation-row-highlight']",
      );
      expect(highlighted?.querySelector("[data-testid='conversation-tool-wall']")).toBeTruthy();
      expect(windowCallsFor(12)).toHaveLength(0);
    });

    it("focuses the search field on ⌘F", async () => {
      mockEvents({ events: threeTurns() });
      await render();

      const input = container.querySelector(
        "[data-testid='transcripts-conversation-search']",
      ) as HTMLInputElement;
      expect(input).toBeTruthy();
      expect(document.activeElement).not.toBe(input);

      await act(async () => {
        window.dispatchEvent(
          new KeyboardEvent("keydown", { key: "f", metaKey: true, bubbles: true }),
        );
      });
      expect(document.activeElement).toBe(input);
    });
  });

  describe("find bar", () => {
    function searchInput() {
      return container.querySelector(
        "[data-testid='transcripts-conversation-search']",
      ) as HTMLInputElement;
    }

    async function pressEnter(shiftKey = false) {
      await act(async () => {
        searchInput().dispatchEvent(
          new KeyboardEvent("keydown", { key: "Enter", shiftKey, bubbles: true }),
        );
      });
    }

    it("steps matches with Enter and Shift+Enter and keeps the transcript up", async () => {
      mockEvents({ events: threeTurns() });
      mockSessionSearch({
        hits: [searchHit(2), searchHit(12)],
        next_after_seq: null,
        scan: "complete",
      });
      await render();
      await typeSearch("needle");

      expect(container.querySelector("[data-testid='transcripts-conversation-list']")).toBeTruthy();
      expect(container.querySelector("[data-testid='transcripts-find-count']")?.textContent).toBe(
        "1/2",
      );
      expect(
        container
          .querySelector("[data-testid='conversation-row-highlight']")
          ?.closest("[data-seq]")
          ?.getAttribute("data-seq"),
      ).toBe("2");

      await pressEnter();
      expect(container.querySelector("[data-testid='transcripts-find-count']")?.textContent).toBe(
        "2/2",
      );
      expect(
        container
          .querySelector("[data-testid='conversation-row-highlight']")
          ?.closest("[data-seq]")
          ?.getAttribute("data-seq"),
      ).toBe("12");

      await pressEnter(true);
      expect(container.querySelector("[data-testid='transcripts-find-count']")?.textContent).toBe(
        "1/2",
      );
    });

    it("scopes You to human only, and close clears the query and returns to All", async () => {
      mockEvents({ events: threeTurns() });
      await render();

      const speakersOf = () =>
        useTelemetrySessionEventSearchMock.mock.calls.map((call) => call[2]?.speakers);
      expect(speakersOf().every((speakers) => speakers === undefined)).toBe(true);
      expect(container.querySelector("[data-testid='transcripts-find-scope-you']")).toBeNull();

      await typeSearch("needle");
      expect(searchInput().value).toBe("needle");

      await click(container.querySelector("[data-testid='transcripts-find-scope-you']"));
      expect(speakersOf().at(-1)).toEqual(["human"]);
      expect(speakersOf().some((speakers) => speakers?.includes("parent_agent"))).toBe(false);

      await click(container.querySelector("[data-testid='transcripts-find-scope-assistant']"));
      expect(speakersOf().at(-1)).toEqual(["assistant"]);

      await click(container.querySelector("[data-testid='transcripts-find-close']"));

      expect(searchInput().value).toBe("");
      expect(container.querySelector("[data-testid='transcripts-find-scope-all']")).toBeNull();
      expect(speakersOf().at(-1)).toBeUndefined();
    });
  });

  describe("turn rail", () => {
    function railTurns() {
      return [
        humanTurn(1, "Prompt number 1", { assistant_text: "first reply" }),
        humanTurn(11, "Prompt number 2", {
          assistant_text: "second reply\nkeeps going\nstill going\nand a fourth",
        }),
        humanTurn(21, "Prompt number 3"),
        humanTurn(31, "Prompt number 4"),
        humanTurn(41, "Prompt number 5"),
        humanTurn(7, "from the parent", { speaker: "parent_agent" }),
      ];
    }

    it("stays hidden below two human turns", async () => {
      mockEvents({ events: [prompt(1, "only one")] });
      mockTurns([humanTurn(1, "only one")]);
      await render();
      expect(container.querySelector("[data-testid='timeline-minimap']")).toBeNull();
    });

    it("draws one tick per human turn, fisheyes the hover, and jumps on click", async () => {
      mockEvents({ events: threeTurns() });
      mockTurns(railTurns());
      await render();

      const rail = container.querySelector("[data-testid='timeline-minimap']");
      expect(rail).toBeTruthy();
      // The ticks are absolute. Without a positioned column they anchor to the
      // viewport and paint down the app nav.
      expect(rail?.parentElement?.className).toContain("relative");
      const ticks = Array.from(rail?.querySelectorAll("button[data-seq]") ?? []);
      expect(ticks.map((node) => node.getAttribute("data-seq"))).toEqual([
        "1",
        "11",
        "21",
        "31",
        "41",
      ]);
      expect(rail?.textContent).not.toContain("from the parent");
      expect(ticks[0]?.getAttribute("aria-label")).toBe("Jump to turn: Prompt number 1");
      expect(ticks[0]?.getAttribute("data-current")).toBe("true");
      expect(ticks.every((node) => (node as HTMLElement).className.includes("top-var"))).toBe(true);
      expect(ticks.map((node) => (node as HTMLElement).style.getPropertyValue("--offset"))).toEqual([
        "0%",
        "25%",
        "50%",
        "75%",
        "100%",
      ]);

      await act(async () => {
        ticks[2]?.dispatchEvent(
          new MouseEvent("mouseover", { bubbles: true, relatedTarget: document.body }),
        );
      });
      expect(ticks.map((node) => node.getAttribute("data-scale"))).toEqual([
        "0.400",
        "0.667",
        "1.000",
        "0.667",
        "0.400",
      ]);
      const preview = container.querySelector("[data-testid='timeline-minimap-preview']");
      expect(preview?.querySelector("p")?.className).toContain("truncate");
      expect(preview?.textContent).toContain("Prompt number 3");

      await act(async () => {
        ticks[1]?.dispatchEvent(
          new MouseEvent("mouseover", { bubbles: true, relatedTarget: document.body }),
        );
      });
      const assistant = container.querySelector(
        "[data-testid='timeline-minimap-preview'] p.line-clamp-3",
      );
      expect(assistant?.textContent).toContain("second reply");
      expect(assistant?.className).toContain("line-clamp-3");

      await click(ticks[1]);
      expect(
        container
          .querySelector("[data-testid='conversation-row-highlight']")
          ?.closest("[data-seq]")
          ?.getAttribute("data-seq"),
      ).toBe("11");
    });

    it("steps turns with the chevrons and scrolls the list from the wheel", async () => {
      mockEvents({ events: threeTurns() });
      mockTurns(railTurns());
      await render();

      const previous = container.querySelector(
        "[aria-label='Previous turn']",
      ) as HTMLButtonElement;
      const next = container.querySelector("[aria-label='Next turn']") as HTMLButtonElement;
      expect(previous.disabled).toBe(true);
      expect(next.disabled).toBe(false);
      await click(next);
      expect(
        container
          .querySelector("[data-testid='conversation-row-highlight']")
          ?.closest("[data-seq]")
          ?.getAttribute("data-seq"),
      ).toBe("11");

      const list = container.querySelector(
        "[data-testid='transcripts-conversation-list']",
      ) as HTMLElement;
      Object.defineProperty(list, "scrollHeight", { configurable: true, value: 4000 });
      Object.defineProperty(list, "clientHeight", { configurable: true, value: 400 });
      const rail = container.querySelector("[data-testid='timeline-minimap']");
      await act(async () => {
        rail?.dispatchEvent(
          new WheelEvent("wheel", { deltaY: 80, bubbles: true, cancelable: true }),
        );
      });
      expect(list.scrollTop).toBe(80);
    });
  });
});
