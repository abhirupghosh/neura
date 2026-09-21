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
  useTelemetryEvents,
  useTelemetrySession,
  useTelemetrySessionBranches,
  useTelemetrySessionEventSearch,
  useTelemetrySessionTree,
  type EventListResponse,
  type SessionEventSearchResponse,
  type TelemetryEvent,
} from "@/lib/api/telemetry";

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
  default: ({
    children,
    href,
    className,
  }: {
    children: React.ReactNode;
    href: string;
    className?: string;
  }) => (
    <a href={href} className={className}>
      {children}
    </a>
  ),
}));

vi.mock("../_components/charts/gantt", () => ({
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
    useTelemetrySessionBranches: vi.fn(),
    useTelemetrySessionEventSearch: vi.fn(),
  };
});

const useTelemetryEventsMock = vi.mocked(useTelemetryEvents);
const useTelemetrySessionMock = vi.mocked(useTelemetrySession);
const useTelemetrySessionTreeMock = vi.mocked(useTelemetrySessionTree);
const useTelemetrySessionBranchesMock = vi.mocked(useTelemetrySessionBranches);
const useTelemetrySessionEventSearchMock = vi.mocked(useTelemetrySessionEventSearch);

/** Debounce the view applies before hitting the server-side session search. */
const SEARCH_DEBOUNCE_MS = 250;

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

function mockSessionSearch(data: SessionEventSearchResponse | undefined) {
  useTelemetrySessionEventSearchMock.mockReturnValue({
    data,
    error: undefined,
    isLoading: false,
    isValidating: false,
    mutate: vi.fn(),
  } as ReturnType<typeof useTelemetrySessionEventSearch>);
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

  function click(element: Element | null | undefined) {
    return act(async () => {
      element?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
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
    expect(testIds("conversation-tool-card")).toHaveLength(3);

    // Order is the reading contract: prompt, then the work it caused.
    const list = container.querySelector("[data-testid='transcripts-conversation-list']");
    const kinds = Array.from(list?.querySelectorAll("[data-row-kind]") ?? []).map((node) =>
      node.getAttribute("data-row-kind"),
    );
    expect(kinds).toEqual(["prompt", "tool", "prompt", "tool", "prompt", "tool"]);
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
    const markersBefore = testIds("conversation-marker").length;

    await click(toggle);

    expect(testIds("conversation-prompt-card")).toHaveLength(3);
    expect(testIds("conversation-marker").length).toBe(markersBefore + 2);
    expect(
      container.querySelector("[data-testid='transcripts-show-plumbing']")?.textContent,
    ).toBe("Hide plumbing");
    // Flattening is cheap, folding is not: the toggle must not re-run it.
    expect(buildSpy.mock.calls.length).toBe(buildsBefore);
  });

  it("pages forward on Load more and appends without duplicating", async () => {
    const first = threeTurns();
    mockEvents({ events: first, next_after_seq: 21 });
    await render();

    expect(testIds("conversation-prompt-card")).toHaveLength(3);
    const loadMore = Array.from(container.querySelectorAll("button")).find(
      (node) => node.textContent === "Load more",
    );
    expect(loadMore).toBeTruthy();

    // The next page is what the hook returns once the watermark moves.
    const second = [prompt(31, "Prompt number 4"), toolCall(32, "call-3", "Read")];
    mockEvents({ events: second, next_after_seq: null });
    await click(loadMore);

    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith(
      "session-1",
      expect.objectContaining({ afterSeq: 21 }),
    );
    const prompts = testIds("conversation-prompt-card");
    expect(prompts).toHaveLength(4);
    expect(prompts[3].textContent).toContain("Prompt number 4");
    // The page that was retained is not also re-appended from `data`.
    expect(testIds("conversation-tool-card")).toHaveLength(4);
    expect(
      Array.from(container.querySelectorAll("button")).some(
        (node) => node.textContent === "Load more",
      ),
    ).toBe(false);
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
      header?.querySelector("[data-testid='conversation-header-tool']")?.textContent,
    ).toBe("claude");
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
    expect(
      container.querySelector("[data-testid='transcripts-session-search-hit']"),
    ).toBeTruthy();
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
      // seq 12 is turn 2's tool call, so the highlight lands on that row.
      expect(highlighted?.querySelector("[data-testid='conversation-tool-card']")).toBeTruthy();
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
      const hit = container.querySelector("[data-testid='transcripts-session-search-hit']");
      expect(hit).toBeTruthy();
      await click(hit);

      const highlighted = container.querySelector(
        "[data-testid='conversation-row-highlight']",
      );
      expect(highlighted?.querySelector("[data-testid='conversation-tool-card']")).toBeTruthy();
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
});
