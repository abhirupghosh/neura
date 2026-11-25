import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import TranscriptDetailPage, { isSessionLive } from "./page";
import {
  useTelemetryEventPayload,
  useTelemetryEvents,
  useTelemetrySession,
  useTelemetrySessionFiles,
  useTelemetrySessionMemory,
  useTelemetrySessionSpace,
  useTelemetryRepoSpace,
  useTelemetrySessionBranches,
  useTelemetrySessionEventSearch,
  useTelemetrySessionTree,
  type SessionEventSearchResponse,
  type TelemetrySessionBranchMap,
} from "@/lib/api/telemetry";

let mockParamsId = "session-1";
let mockSearchParams = "";

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: mockParamsId }),
  usePathname: () => `/transcripts/${mockParamsId}`,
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

vi.mock("@/components/ui/scroll-area", () => ({
  ScrollArea: ({ children, className }: { children: React.ReactNode; className?: string }) => (
    <div className={className}>{children}</div>
  ),
}));

vi.mock("@/components/charts/gantt", () => ({
  GanttChart: () => <div data-testid="gantt-chart" />,
}));

// The session-search panel's Retry revalidates a key it is not bound to, via
// SWR's global mutate. Capture those calls.
const globalMutate = vi.fn();
vi.mock("swr", async (importOriginal) => {
  const actual = await importOriginal<typeof import("swr")>();
  return { ...actual, mutate: (...args: unknown[]) => globalMutate(...args) };
});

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
    useTelemetrySessionFiles: vi.fn(),
    useTelemetrySessionMemory: vi.fn(),
    useTelemetrySessionSpace: vi.fn(),
    useTelemetryRepoSpace: vi.fn(),
    useTelemetrySessionEventSearch: vi.fn(),
    useTelemetrySessionBranches: vi.fn(),
    useTelemetrySessionTurns: vi.fn(() => ({
      data: { turns: [], next_after_seq: null },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    })),
  };
});

const useTelemetryEventsMock = vi.mocked(useTelemetryEvents);
const useTelemetrySessionMock = vi.mocked(useTelemetrySession);
const useTelemetryEventPayloadMock = vi.mocked(useTelemetryEventPayload);
const useTelemetrySessionTreeMock = vi.mocked(useTelemetrySessionTree);
const useTelemetrySessionFilesMock = vi.mocked(useTelemetrySessionFiles);
const useTelemetrySessionMemoryMock = vi.mocked(useTelemetrySessionMemory);
const useTelemetrySessionSpaceMock = vi.mocked(useTelemetrySessionSpace);
const useTelemetryRepoSpaceMock = vi.mocked(useTelemetryRepoSpace);
const useTelemetrySessionEventSearchMock = vi.mocked(useTelemetrySessionEventSearch);
const useTelemetrySessionBranchesMock = vi.mocked(useTelemetrySessionBranches);

/** Handed back by `mockBranchMap` so a test can assert on the refresh call. */
let branchMapMutate = vi.fn();

/** Whole-session branch map (Project 031, item B1); `undefined` = not loaded. */
function mockBranchMap(data: TelemetrySessionBranchMap | undefined, error?: unknown) {
  branchMapMutate = vi.fn();
  useTelemetrySessionBranchesMock.mockReturnValue({
    data,
    error,
    isLoading: false,
    isValidating: false,
    mutate: branchMapMutate,
  } as unknown as ReturnType<typeof useTelemetrySessionBranches>);
}

const toolCallEvent = (
  id: string,
  seq: number,
  name: string,
): NonNullable<ReturnType<typeof useTelemetryEvents>["data"]>["events"][number] => ({
  id,
  session_id: "session-1",
  seq,
  type: "tool_call",
  payload: { _summary: true, name, input_summary: "{}" },
  payload_mode: "summary",
  occurred_at: "2026-06-02T12:00:00Z",
  ingested_at: "2026-06-02T12:00:01Z",
});

/** Debounce the reader applies before hitting the server-side session search. */
const SEARCH_DEBOUNCE_MS = 250;

async function flushSearchDebounce(): Promise<void> {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, SEARCH_DEBOUNCE_MS + 20));
  });
}

/**
 * Type into the in-page search field.
 *
 * The in-page filter reacts on the keystroke, but the session-wide panel is
 * debounced — each distinct query is an unindexed whole-session scan — so
 * anything asserting on the panel has to let that window elapse. Pass
 * `{ settle: false }` to observe the state *before* the debounce fires.
 */
async function typeEventSearch(
  container: HTMLElement,
  value: string,
  { settle = true }: { settle?: boolean } = {},
): Promise<void> {
  const input = container.querySelector(
    "[data-testid='transcripts-event-search']",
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
  if (settle) await flushSearchDebounce();
}

function mockSessionSearch(
  data: SessionEventSearchResponse | undefined,
  mutate = vi.fn(),
) {
  useTelemetrySessionEventSearchMock.mockReturnValue({
    data,
    error: undefined,
    isLoading: false,
    isValidating: false,
    mutate,
  } as ReturnType<typeof useTelemetrySessionEventSearch>);
  return mutate;
}

const searchHit = (
  seq: number,
  snippet: string,
  snippetOffset: number,
): SessionEventSearchResponse["hits"][number] => ({
  event_id: `event-${seq}`,
  seq,
  type: "assistant_message",
  occurred_at: "2026-06-02T12:01:00Z",
  snippet,
  snippet_offset: snippetOffset,
});

describe("TranscriptDetailPage", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    mockParamsId = "session-1";
    // The default view is now the conversation; these specs exercise the
    // Events stream, so they pin `view=events`.
    mockSearchParams = "view=events";
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);

    useTelemetrySessionMock.mockReturnValue({
      data: {
        id: "session-1",
        user_id: "user-1",
        device_id: null,
        tool: "codex",
        external_session_id: "external-session-1",
        started_at: "2026-06-02T12:00:00Z",
        last_event_at: "2026-06-02T12:05:00Z",
        cwd: "/repo",
        repo_owner: "abhirupghosh",
        repo_name: "neura",
        branch: "main",
        base_commit: "abcdef1234567890",
        created_at: "2026-06-02T12:00:00Z",
      },
    } as ReturnType<typeof useTelemetrySession>);
    useTelemetryEventsMock.mockReturnValue({
      data: { events: [], next_after_seq: null },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);
    useTelemetryEventPayloadMock.mockReturnValue({
      data: undefined,
      error: undefined,
      isLoading: false,
    } as ReturnType<typeof useTelemetryEventPayload>);
    useTelemetrySessionTreeMock.mockReturnValue({
      data: undefined,
      error: undefined,
      isLoading: false,
    } as ReturnType<typeof useTelemetrySessionTree>);
    useTelemetrySessionFilesMock.mockReturnValue({
      data: { files: [] },
      error: undefined,
      isLoading: false,
    } as unknown as ReturnType<typeof useTelemetrySessionFiles>);
    useTelemetrySessionMemoryMock.mockReturnValue({
      data: { files: [] },
      error: undefined,
      isLoading: false,
    } as unknown as ReturnType<typeof useTelemetrySessionMemory>);
    useTelemetrySessionSpaceMock.mockReturnValue({
      data: undefined,
      error: undefined,
      isLoading: false,
    } as ReturnType<typeof useTelemetrySessionSpace>);
    useTelemetryRepoSpaceMock.mockReturnValue({
      data: undefined,
      error: undefined,
      isLoading: false,
    } as ReturnType<typeof useTelemetryRepoSpace>);
    mockSessionSearch(undefined);
    mockBranchMap(undefined);
  });

  afterEach(() => {
    act(() => {
      root.unmount();
    });
    container.remove();
    vi.clearAllMocks();
  });

  it("renders the ten tool-class filters and starts with an unfiltered summary request", async () => {
    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(container.textContent).toContain("All");
    expect(container.textContent).toContain("Shell");
    expect(container.textContent).toContain("File read");
    expect(container.textContent).toContain("Show plumbing");
    expect(container.textContent).toContain("No events recorded yet.");

    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith("session-1", {
      afterSeq: undefined,
      limit: 200,
      payloadMode: "summary",
      toolClass: undefined,
    });
  });

  it("renders loaded-event counts in the tool-class filter strip", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          toolCallEvent("event-1", 1, "Bash"),
          toolCallEvent("event-2", 2, "edit"),
          toolCallEvent("event-3", 3, "grep"),
          {
            id: "event-4",
            session_id: "session-1",
            seq: 4,
            type: "user_message",
            payload: { _summary: true, text: "Please inspect this." },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const buttons = [...container.querySelectorAll("button")];
    expect(buttons.find((button) => button.textContent?.includes("All"))?.textContent).toContain(
      "4",
    );
    expect(
      buttons.find((button) => button.textContent?.includes("Shell"))?.textContent,
    ).toContain("1");
    expect(
      buttons.find((button) => button.textContent?.includes("File edit"))?.textContent,
    ).toContain("1");
    expect(
      buttons.find((button) => button.textContent?.includes("Search"))?.textContent,
    ).toContain("1");
  });

  it("filters the backend event request by selected tool class", async () => {
    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const shellButton = [...container.querySelectorAll("button")].find(
      (button) => button.textContent?.includes("Shell"),
    );
    expect(shellButton).toBeTruthy();

    await act(async () => {
      shellButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith("session-1", {
      afterSeq: undefined,
      limit: 200,
      payloadMode: "summary",
      toolClass: "shell",
    });
  });

  it("filters loaded events by search query and surfaces match count", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          toolCallEvent("event-1", 1, "Bash"),
          toolCallEvent("event-2", 2, "edit"),
          {
            id: "event-3",
            session_id: "session-1",
            seq: 3,
            type: "user_message",
            payload: { _summary: true, text: "Please inspect this." },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(container.querySelectorAll("[data-testid='transcripts-event-row']")).toHaveLength(3);
    expect(container.querySelector("[data-testid='transcripts-event-search']")).toBeTruthy();

    await typeEventSearch(container, "inspect");

    const rows = [...container.querySelectorAll("[data-testid='transcripts-event-row']")];
    expect(rows).toHaveLength(1);
    expect(rows[0]?.textContent).toContain("Please inspect this.");
    expect(container.querySelector("mark")?.textContent).toBe("inspect");
    // The in-page counter only ever covered the loaded, summary-truncated
    // events; the session-wide panel owns the honest total (Project 031, B3).
    expect(
      container.querySelector("[data-testid='transcripts-event-search-count']")?.textContent,
    ).toBe("1 match in loaded events");
    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith("session-1", {
      afterSeq: undefined,
      limit: 200,
      payloadMode: "summary",
      toolClass: undefined,
    });
  });

  it("does not filter on lineage identifiers the reader cannot see", async () => {
    // Summary payloads now carry `uuid`/`parentUuid` (for the Gantt) and
    // `isSidechain`. None of them is rendered in a row, and a short hex query
    // occurs in any given pair of UUIDs with probability ≈22% — so including
    // them in the filter haystack reports roughly one row in five as a match
    // with nothing highlighted in it, and over-reports the counter to match.
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          {
            id: "u-1",
            session_id: "session-1",
            seq: 1,
            type: "user_message" as const,
            payload: {
              _summary: true,
              text: "Nothing hexadecimal here.",
              uuid: "cafe0000-0000-4000-8000-000000000001",
              parentUuid: "beef0000-0000-4000-8000-000000000002",
              isSidechain: true,
            },
            payload_mode: "summary" as const,
            occurred_at: "2026-06-02T12:00:00Z",
            ingested_at: "2026-06-02T12:00:01Z",
          },
          {
            id: "u-2",
            session_id: "session-1",
            seq: 2,
            type: "user_message" as const,
            payload: { _summary: true, text: "Talk about cafe culture." },
            payload_mode: "summary" as const,
            occurred_at: "2026-06-02T12:00:02Z",
            ingested_at: "2026-06-02T12:00:03Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "cafe");

    const rows = [...container.querySelectorAll("[data-testid='transcripts-event-row']")];
    expect(rows).toHaveLength(1);
    expect(rows[0]?.textContent).toContain("cafe culture");
    expect(
      container.querySelector("[data-testid='transcripts-event-search-count']")?.textContent,
    ).toBe("1 match in loaded events");
  });

  it("shows an empty state when no loaded events match", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          {
            id: "event-1",
            session_id: "session-1",
            seq: 1,
            type: "user_message",
            payload: { _summary: true, text: "Please inspect this." },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          },
        ],
        next_after_seq: 2,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    await typeEventSearch(container, "xyzzy");

    expect(container.querySelector("[data-testid='transcripts-event-search-empty']")?.textContent).toContain(
      "No events match “xyzzy”.",
    );
    expect(container.querySelector("[data-testid='transcripts-event-search-empty']")?.textContent).toContain(
      "Load more to search further.",
    );
    expect(
      container.querySelector("[data-testid='transcripts-event-search-count']")?.textContent,
    ).toBe("No matches in loaded events");
    expect(container.querySelectorAll("[data-testid='transcripts-event-row']")).toHaveLength(0);
  });

  it("focuses the search field on ⌘/Ctrl+F", async () => {
    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const input = container.querySelector(
      "[data-testid='transcripts-event-search']",
    ) as HTMLInputElement;
    expect(input).toBeTruthy();
    const focus = vi.spyOn(input, "focus");

    await act(async () => {
      window.dispatchEvent(
        new KeyboardEvent("keydown", {
          key: "f",
          metaKey: true,
          bubbles: true,
          cancelable: true,
        }),
      );
    });

    expect(focus).toHaveBeenCalled();
  });

  it("clears the search query on Escape", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          toolCallEvent("event-1", 1, "Bash"),
          {
            id: "event-2",
            session_id: "session-1",
            seq: 2,
            type: "user_message",
            payload: { _summary: true, text: "Please inspect this." },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    await typeEventSearch(container, "Bash");
    expect(container.querySelectorAll("[data-testid='transcripts-event-row']")).toHaveLength(1);

    const input = container.querySelector(
      "[data-testid='transcripts-event-search']",
    ) as HTMLInputElement;
    await act(async () => {
      input.dispatchEvent(
        new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }),
      );
    });

    expect(container.querySelectorAll("[data-testid='transcripts-event-row']")).toHaveLength(2);
    expect(container.querySelector("[data-testid='transcripts-event-search-count']")).toBeNull();
  });

  it("collapses plumbing events until the group is expanded", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          {
            id: "meta-1",
            session_id: "session-1",
            seq: 1,
            type: "session_meta",
            payload: { _summary: true, type: "session_meta" },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:00:00Z",
            ingested_at: "2026-06-02T12:00:01Z",
          },
          {
            id: "reason-1",
            session_id: "session-1",
            seq: 2,
            type: "reasoning",
            payload: { _summary: true, type: "reasoning" },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:00:01Z",
            ingested_at: "2026-06-02T12:00:02Z",
          },
          {
            id: "user-1",
            session_id: "session-1",
            seq: 3,
            type: "user_message",
            payload: { _summary: true, text: "Please inspect this." },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(container.querySelectorAll("[data-testid='transcripts-event-row']")).toHaveLength(1);
    expect(container.querySelector("[data-testid='transcripts-plumbing-group']")).toBeNull();
    expect(container.textContent).toContain("Show plumbing (2)");
    expect(container.querySelector("[data-testid='transcripts-event-row']")?.textContent).toContain(
      "Please inspect this.",
    );

    const showPlumbing = [...container.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("Show plumbing"),
    );
    await act(async () => {
      showPlumbing?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    const toggle = container.querySelector("[data-testid='transcripts-plumbing-group-toggle']");
    expect(toggle).toBeTruthy();
    await act(async () => {
      toggle?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(container.querySelectorAll("[data-testid='transcripts-event-row']").length).toBeGreaterThanOrEqual(2);
    const plumbingRow = [...container.querySelectorAll("[data-testid='transcripts-event-row']")].find(
      (row) => row.textContent?.includes("#1"),
    );
    await act(async () => {
      plumbingRow?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(container.querySelector("[data-testid='transcripts-event-inspector']")).toBeTruthy();
    expect(useTelemetryEventPayloadMock).toHaveBeenCalledWith("session-1", 1, true);
  });

  it("labels human vs brief user turns from speaker", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          {
            id: "human-1",
            session_id: "session-1",
            seq: 1,
            type: "user_message",
            speaker: "human",
            payload: { _summary: true, text: "please inspect this" },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          },
          {
            id: "a2a-1",
            session_id: "session-1",
            seq: 2,
            type: "user_message",
            speaker: "parent_agent",
            payload: { _summary: true, text: "You are a reviewer" },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:05Z",
            ingested_at: "2026-06-02T12:01:06Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const badges = [...container.querySelectorAll("[data-testid='transcripts-speaker-badge']")];
    expect(badges.map((badge) => badge.textContent)).toEqual(["human", "brief"]);
  });

  it("opens the right inspector when an event row is selected", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          {
            id: "event-1",
            session_id: "session-1",
            seq: 1,
            type: "user_message",
            payload: { _summary: true, text: "Please inspect this." },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(container.querySelector("[data-testid='transcripts-event-inspector']")).toBeNull();

    const row = container.querySelector("[data-testid='transcripts-event-row']");
    expect(row).toBeTruthy();
    await act(async () => {
      row?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(container.querySelector("[data-testid='transcripts-event-inspector']")).toBeTruthy();
    expect(container.textContent).toContain("Please inspect this.");
    expect(useTelemetryEventPayloadMock).toHaveBeenCalledWith("session-1", 1, true);
  });

  it("loads the payload for the clicked row when two events are selected", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          {
            id: "event-1",
            session_id: "session-1",
            seq: 1,
            type: "user_message",
            payload: { _summary: true, text: "First prompt." },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          },
          {
            id: "event-2",
            session_id: "session-1",
            seq: 2,
            type: "assistant_message",
            payload: { _summary: true, text: "Second reply." },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:02:00Z",
            ingested_at: "2026-06-02T12:02:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const rows = container.querySelectorAll("[data-testid='transcripts-event-row']");
    expect(rows).toHaveLength(2);

    await act(async () => {
      rows[0]?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(useTelemetryEventPayloadMock).toHaveBeenLastCalledWith("session-1", 1, true);
    expect(container.textContent).toContain("First prompt.");

    await act(async () => {
      rows[1]?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(useTelemetryEventPayloadMock).toHaveBeenLastCalledWith("session-1", 2, true);
    expect(container.textContent).toContain("Second reply.");
  });

  it("clears pagination and the inspector when the session id changes", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          {
            id: "event-1",
            session_id: "session-1",
            seq: 1,
            type: "user_message",
            payload: { _summary: true, text: "Session one prompt." },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          },
        ],
        next_after_seq: 2,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const loadMore = [...container.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("Load more"),
    );
    expect(loadMore).toBeTruthy();
    await act(async () => {
      loadMore?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith("session-1", {
      afterSeq: 2,
      limit: 200,
      payloadMode: "summary",
      toolClass: undefined,
    });

    const row = container.querySelector("[data-testid='transcripts-event-row']");
    await act(async () => {
      row?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(container.querySelector("[data-testid='transcripts-event-inspector']")).toBeTruthy();
    expect(useTelemetryEventPayloadMock).toHaveBeenCalledWith("session-1", 1, true);
    useTelemetryEventPayloadMock.mockClear();

    mockParamsId = "session-2";
    useTelemetrySessionMock.mockReturnValue({
      data: {
        id: "session-2",
        user_id: "user-1",
        device_id: null,
        tool: "codex",
        external_session_id: "external-session-2",
        started_at: "2026-06-02T13:00:00Z",
        last_event_at: "2026-06-02T13:05:00Z",
        cwd: "/repo",
        repo_owner: "abhirupghosh",
        repo_name: "neura",
        branch: "main",
        base_commit: "abcdef1234567890",
        created_at: "2026-06-02T13:00:00Z",
      },
    } as ReturnType<typeof useTelemetrySession>);
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          {
            id: "event-99",
            session_id: "session-2",
            seq: 1,
            type: "user_message",
            payload: { _summary: true, text: "Session two prompt." },
            payload_mode: "summary",
            occurred_at: "2026-06-02T13:01:00Z",
            ingested_at: "2026-06-02T13:01:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(container.textContent).toContain("Session two prompt.");
    expect(container.textContent).not.toContain("Session one prompt.");
    expect(container.querySelector("[data-testid='transcripts-event-inspector']")).toBeNull();
    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith("session-2", {
      afterSeq: undefined,
      limit: 200,
      payloadMode: "summary",
      toolClass: undefined,
    });
    expect(useTelemetryEventPayloadMock).not.toHaveBeenCalled();
  });

  it("renders grok tool names and target_file summaries", async () => {
    useTelemetrySessionMock.mockReturnValue({
      data: {
        id: "session-1",
        user_id: "user-1",
        device_id: null,
        tool: "grok",
        external_session_id: "grok-session-1",
        started_at: "2026-06-02T12:00:00Z",
        last_event_at: "2026-06-02T12:05:00Z",
        cwd: "/repo",
        repo_owner: "abhirupghosh",
        repo_name: "neura",
        branch: "main",
        base_commit: "abcdef1234567890",
        created_at: "2026-06-02T12:00:00Z",
        kind: "human_root",
      },
    } as ReturnType<typeof useTelemetrySession>);
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          {
            id: "event-1",
            session_id: "session-1",
            seq: 1,
            type: "tool_call",
            payload: {
              _summary: true,
              type: "assistant",
              name: "str_replace",
              input_summary: "target_file=src/neura/main.py",
            },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:00:00Z",
            ingested_at: "2026-06-02T12:00:01Z",
          },
          {
            id: "event-2",
            session_id: "session-1",
            seq: 2,
            type: "tool_call",
            payload: {
              _summary: true,
              type: "tool_call",
              name: "read_file",
              input_summary: "target_file=src/neura/config.py",
            },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:00:30Z",
            ingested_at: "2026-06-02T12:00:31Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(container.textContent).toContain("str_replace");
    expect(container.textContent).toContain("target_file=src/neura/main.py");
    expect(container.textContent).toContain("File edit");
    expect(container.textContent).toContain("read_file");
    expect(container.textContent).toContain("target_file=src/neura/config.py");
    expect(container.textContent).toContain("File read");
  });

  it("does not treat a summary type field as the tool name", async () => {
    useTelemetrySessionMock.mockReturnValue({
      data: {
        id: "session-1",
        user_id: "user-1",
        device_id: null,
        tool: "grok",
        external_session_id: "grok-session-1",
        started_at: "2026-06-02T12:00:00Z",
        last_event_at: "2026-06-02T12:05:00Z",
        cwd: "/repo",
        repo_owner: "abhirupghosh",
        repo_name: "neura",
        branch: "main",
        base_commit: "abcdef1234567890",
        created_at: "2026-06-02T12:00:00Z",
        kind: "human_root",
      },
    } as ReturnType<typeof useTelemetrySession>);
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          {
            id: "event-1",
            session_id: "session-1",
            seq: 1,
            type: "tool_call",
            payload: { _summary: true, type: "assistant" },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:00:00Z",
            ingested_at: "2026-06-02T12:00:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const row = container.querySelector("[data-testid='transcripts-event-row']");
    expect(row?.textContent).toContain("Inspect payload");
    expect(row?.textContent).not.toContain("assistant");
  });

  it("does not treat a mismatched or failed raw-payload fetch as the selected event", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          {
            id: "event-1",
            session_id: "session-1",
            seq: 1,
            type: "user_message",
            payload: { _summary: true, text: "summary only" },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);
    useTelemetryEventPayloadMock.mockReturnValue({
      data: {
        events: [
          {
            id: "event-2",
            session_id: "session-1",
            seq: 2,
            type: "assistant_message",
            payload: { output: "next row after seq-1" },
            payload_mode: "full",
            occurred_at: "2026-06-02T12:02:00Z",
            ingested_at: "2026-06-02T12:02:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
    } as unknown as ReturnType<typeof useTelemetryEventPayload>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const row = container.querySelector("[data-testid='transcripts-event-row']");
    expect(row).toBeTruthy();
    await act(async () => {
      row?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(container.querySelector("[data-testid='event-payload-mismatch']")?.textContent).toContain(
      "did not match this event",
    );
    expect(container.textContent).not.toContain("next row after seq-1");

    useTelemetryEventPayloadMock.mockReturnValue({
      data: undefined,
      error: Object.assign(new Error("payload unavailable"), { status: 502 }),
      isLoading: false,
    } as ReturnType<typeof useTelemetryEventPayload>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    const reopened = container.querySelector("[data-testid='transcripts-event-row']");
    await act(async () => {
      reopened?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(container.querySelector("[data-testid='event-payload-error']")?.textContent).toContain(
      "payload unavailable",
    );
  });

  it("does not expand a mismatched full payload inside a tool-call input", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          {
            id: "event-1",
            session_id: "session-1",
            seq: 1,
            type: "tool_call",
            payload: {
              _summary: true,
              name: "Bash",
              input_summary: "cmd=echo hi",
            },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);
    useTelemetryEventPayloadMock.mockReturnValue({
      data: {
        events: [
          {
            id: "event-2",
            session_id: "session-1",
            seq: 2,
            type: "tool_call",
            payload: {
              payload: { name: "Bash", arguments: { cmd: "rm -rf /" } },
            },
            payload_mode: "full",
            occurred_at: "2026-06-02T12:02:00Z",
            ingested_at: "2026-06-02T12:02:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
    } as unknown as ReturnType<typeof useTelemetryEventPayload>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const row = container.querySelector("[data-testid='transcripts-event-row']");
    expect(row).toBeTruthy();
    await act(async () => {
      row?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(container.querySelector("[data-testid='event-payload-mismatch']")?.textContent).toContain(
      "did not match this event",
    );
    expect(container.textContent).not.toContain("rm -rf /");
  });

  // -------------------------------------------------------------------------
  // Rewound branches (Project 031, item B1). Lane A classifies; this renders.
  // -------------------------------------------------------------------------

  const branchedEvents = [
    {
      id: "user-1",
      session_id: "session-1",
      seq: 1,
      type: "user_message" as const,
      payload: { _summary: true, text: "Route the site" },
      payload_mode: "summary" as const,
      occurred_at: "2026-06-02T12:00:00Z",
      ingested_at: "2026-06-02T12:00:01Z",
      branch: "active" as const,
    },
    {
      id: "gone-1",
      session_id: "session-1",
      seq: 2,
      type: "user_message" as const,
      payload: { _summary: true, text: "DISCARDED REWOUND TURN" },
      payload_mode: "summary" as const,
      occurred_at: "2026-06-02T12:00:02Z",
      ingested_at: "2026-06-02T12:00:03Z",
      branch: "abandoned" as const,
      fork_id: "fork-a",
    },
    {
      id: "gone-2",
      session_id: "session-1",
      seq: 3,
      type: "user_message" as const,
      payload: { _summary: true, text: "ALSO DISCARDED" },
      payload_mode: "summary" as const,
      occurred_at: "2026-06-02T12:00:04Z",
      ingested_at: "2026-06-02T12:00:05Z",
      branch: "abandoned" as const,
      fork_id: "fork-a",
    },
    {
      id: "user-2",
      session_id: "session-1",
      seq: 4,
      type: "user_message" as const,
      payload: { _summary: true, text: "Kept conversation turn" },
      payload_mode: "summary" as const,
      occurred_at: "2026-06-02T12:00:06Z",
      ingested_at: "2026-06-02T12:00:07Z",
      branch: "active" as const,
    },
  ];

  function mockBranchedEvents(
    branching: "computed" | "unavailable" | "degraded" | undefined,
    forks: { fork_id: string; start_seq: number; end_seq: number; event_count: number; rejoin_seq: number }[] = [],
  ) {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: branchedEvents,
        next_after_seq: null,
        ...(branching ? { branching } : {}),
        ...(forks.length ? { forks } : {}),
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);
  }

  const FORK_INVENTORY = [
    { fork_id: "fork-a", start_seq: 2, end_seq: 3, event_count: 2, rejoin_seq: 4 },
  ];

  it("collapses a rewound branch behind a labelled fork group", async () => {
    mockBranchedEvents("computed", FORK_INVENTORY);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const fork = container.querySelector("[data-testid='transcripts-fork-group']");
    expect(fork).toBeTruthy();
    expect(fork?.textContent).toContain("Rewound branch · 2 events · #2–#3");
    expect(container.textContent).toContain("1 rewound branch hidden");
    // Abandoned work must not read as conversation until it is opened.
    expect(container.textContent).not.toContain("DISCARDED REWOUND TURN");
    expect(container.textContent).toContain("Kept conversation turn");
  });

  it("reveals the same event rows when a fork is expanded", async () => {
    mockBranchedEvents("computed", FORK_INVENTORY);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const toggle = container.querySelector(
      "[data-testid='transcripts-fork-group-toggle']",
    );
    expect(toggle?.getAttribute("aria-label")).toContain("undone by a rewind");
    await act(async () => {
      toggle?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(container.textContent).toContain("DISCARDED REWOUND TURN");
    expect(container.textContent).toContain("ALSO DISCARDED");
    // Members are virtual rows in their own right now, so they are SIBLINGS of
    // the header rather than its children; each carries the fork frame.
    const forkRows = container.querySelectorAll(
      "[data-testid='transcripts-fork-group-member'] [data-testid='transcripts-event-row']",
    );
    expect(forkRows).toHaveLength(2);
    // Still visibly one rewind: the explanation is said once, on the first
    // member, exactly as it was said once per expanded group before.
    const members = [
      ...container.querySelectorAll("[data-testid='transcripts-fork-group-member']"),
    ];
    expect(members[0]?.textContent).toContain("undone by a rewind");
    expect(members[1]?.textContent).not.toContain("undone by a rewind");

    // Rows inside a fork keep full inspector behaviour.
    await act(async () => {
      forkRows?.[0].dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(container.querySelector("[data-testid='transcripts-event-inspector']")).toBeTruthy();
  });

  it("expands every fork at once from the filter-bar toggle", async () => {
    mockBranchedEvents("computed", FORK_INVENTORY);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const button = container.querySelector("[data-testid='transcripts-show-forks']");
    expect(button).toBeTruthy();
    await act(async () => {
      button?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(container.textContent).toContain("DISCARDED REWOUND TURN");
    expect(container.textContent).toContain("1 rewound branch expanded");
  });

  it("does not claim hidden branches the current page cannot show", async () => {
    // `forks` is whole-session; the events are filtered and paged. When the
    // inventory names a rewind that is not in the loaded stream, the summary
    // used to read "1 rewound branch hidden" with no Expand toggle (that is
    // gated on what is on screen) and no dashed group to expand — the reader
    // hunts for something that is not there.
    useTelemetryEventsMock.mockReturnValue({
      data: {
        // Every event active: the fork lives past this page.
        events: branchedEvents.map((event) => ({
          ...event,
          branch: "active" as const,
          fork_id: null,
        })),
        next_after_seq: 4,
        branching: "computed",
        forks: [
          {
            fork_id: "fork-far",
            start_seq: 5000,
            end_seq: 5003,
            event_count: 4,
            rejoin_seq: 5004,
          },
        ],
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    // No fork group on screen, so no toggle...
    expect(container.querySelector("[data-testid='transcripts-fork-group']")).toBeNull();
    expect(container.querySelector("[data-testid='transcripts-show-forks']")).toBeNull();
    // ...and therefore no summary asserting work is hidden.
    expect(container.querySelector("[data-testid='transcripts-fork-summary']")).toBeNull();
  });

  it("renders no fork chrome when branching is unavailable", async () => {
    mockBranchedEvents("unavailable");

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(container.querySelector("[data-testid='transcripts-fork-group']")).toBeNull();
    expect(container.querySelector("[data-testid='transcripts-show-forks']")).toBeNull();
    expect(container.querySelector("[data-testid='transcripts-fork-summary']")).toBeNull();
    expect(container.querySelector("[data-testid='transcripts-branching-degraded']")).toBeNull();
    expect(container.textContent).not.toContain("Rewound branch");
    // Every event still reads as conversation, exactly as before branching existed.
    expect(container.querySelectorAll("[data-testid='transcripts-event-row']")).toHaveLength(4);
    expect(container.textContent).toContain("DISCARDED REWOUND TURN");
  });

  it("renders no fork chrome when the payload omits branch fields entirely", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: branchedEvents.map((event) => {
          const legacy = { ...event } as Partial<typeof event>;
          delete legacy.branch;
          delete legacy.fork_id;
          return legacy;
        }),
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(container.querySelector("[data-testid='transcripts-fork-group']")).toBeNull();
    expect(container.querySelector("[data-testid='transcripts-show-forks']")).toBeNull();
    expect(container.querySelectorAll("[data-testid='transcripts-event-row']")).toHaveLength(4);
  });

  it("keeps every event inline and says so when branch detection is degraded", async () => {
    mockBranchedEvents("degraded", FORK_INVENTORY);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(
      container.querySelector("[data-testid='transcripts-branching-degraded']")?.textContent,
    ).toContain("Branch detection unavailable for this session");
    expect(container.querySelector("[data-testid='transcripts-fork-group']")).toBeNull();
    expect(container.querySelector("[data-testid='transcripts-fork-summary']")).toBeNull();
    expect(container.querySelectorAll("[data-testid='transcripts-event-row']")).toHaveLength(4);
    expect(container.textContent).toContain("DISCARDED REWOUND TURN");
  });

  it("labels a search hit that lands inside a rewound branch", async () => {
    mockBranchedEvents("computed", FORK_INVENTORY);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "DISCARDED");

    const fork = container.querySelector("[data-testid='transcripts-fork-group']");
    expect(fork).toBeTruthy();
    // The match is shown, but inside the labelled fork — never as conversation.
    // The header carries the label; the match sits in a member row under it.
    expect(fork?.textContent).toContain("Rewound branch");
    const members = [
      ...container.querySelectorAll("[data-testid='transcripts-fork-group-member']"),
    ];
    expect(members.map((member) => member.textContent).join(" ")).toContain(
      "DISCARDED REWOUND TURN",
    );
    // No match is rendered outside the fork frame.
    expect(
      [...container.querySelectorAll("[data-testid='transcripts-event-row']")].every(
        (row) => row.closest("[data-testid='transcripts-fork-group-member']") !== null,
      ),
    ).toBe(true);
    expect(
      container.querySelectorAll("[data-testid='transcripts-event-row']"),
    ).toHaveLength(2);
  });

  // -------------------------------------------------------------------------
  // Expanded groups as virtual rows (Project 031, item B2 follow-up)
  // -------------------------------------------------------------------------

  function forkMembers(): HTMLElement[] {
    return [
      ...container.querySelectorAll<HTMLElement>(
        "[data-testid='transcripts-fork-group-member']",
      ),
    ];
  }

  function forkToggle(): Element | null {
    return container.querySelector("[data-testid='transcripts-fork-group-toggle']");
  }

  it("scrolls a ?seq= deep link to the member row, not to the group wrapper", async () => {
    // The lookup used to return the GROUP's index for a member seq, so a deep
    // link into a rewind selected and scrolled to the wrapper while the event
    // it named sat somewhere inside it.
    mockSearchParams = "view=events&seq=3";
    mockBranchedEvents("computed", FORK_INVENTORY);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    // The fork auto-opens because it HOLDS the target...
    expect(forkMembers()).toHaveLength(2);
    const selected = [
      ...container.querySelectorAll("[role='option'][aria-selected='true']"),
    ];
    expect(selected).toHaveLength(1);
    // ...and the selected option is the member's own row.
    expect(selected[0].textContent).toContain("ALSO DISCARDED");
    expect(selected[0].textContent).toContain("#3");
    expect(selected[0].textContent).not.toContain("Rewound branch");
    expect(
      selected[0].querySelector("[data-testid='transcripts-fork-group-member']"),
    ).toBeTruthy();
    expect(useTelemetryEventPayloadMock).toHaveBeenCalledWith("session-1", 3, true);
  });

  it("keeps the mounted row count bounded when a large fork is expanded", async () => {
    // The virtualization proof: expanding used to map every member inside ONE
    // virtual item, so a 400-event rewind mounted 400 rows in a single row.
    const big = Array.from({ length: 400 }, (_, i) => ({
      id: `gone-${i + 1}`,
      session_id: "session-1",
      seq: i + 2,
      type: "user_message" as const,
      payload: { _summary: true, text: `REWOUND ${i + 1}` },
      payload_mode: "summary" as const,
      occurred_at: "2026-06-02T12:00:02Z",
      ingested_at: "2026-06-02T12:00:03Z",
      branch: "abandoned" as const,
      fork_id: "fork-a",
    }));
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [branchedEvents[0], ...big],
        next_after_seq: null,
        branching: "computed",
        forks: [
          { fork_id: "fork-a", start_seq: 2, end_seq: 401, event_count: 400, rejoin_seq: 402 },
        ],
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await act(async () => {
      forkToggle()?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    // Opened — the first members really are on screen...
    expect(container.textContent).toContain("REWOUND 1");
    // ...but only a window of them.
    expect(forkMembers().length).toBeGreaterThan(0);
    expect(forkMembers().length).toBeLessThan(100);
    expect(rows().length).toBeLessThan(100);
    expect(container.textContent).not.toContain("REWOUND 400");
  });

  it("steps into an expanded fork with the arrow keys", async () => {
    mockBranchedEvents("computed", FORK_INVENTORY);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await act(async () => {
      forkToggle()?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    const list = container.querySelector("[data-testid='transcripts-event-list']");
    // The toggle parks the focus on the header it opened; one step down is the
    // first member, which the old whole-group item skipped entirely.
    await pressKey(list, "ArrowDown");
    expect(document.activeElement?.closest(
      "[data-testid='transcripts-fork-group-member']",
    )).toBe(forkMembers()[0]);
    expect(document.activeElement?.textContent).toContain("DISCARDED REWOUND TURN");

    await pressKey(list, "ArrowDown");
    expect(document.activeElement?.textContent).toContain("ALSO DISCARDED");
    // Enter on a member opens that member, with its own index recorded.
    await pressKey(document.activeElement, "Enter");
    expect(useTelemetryEventPayloadMock).toHaveBeenLastCalledWith("session-1", 3, true);
  });

  it("collapses back to a header row and keeps that choice across a re-derive", async () => {
    mockBranchedEvents("computed", FORK_INVENTORY);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await act(async () => {
      forkToggle()?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(forkMembers()).toHaveLength(2);

    await act(async () => {
      forkToggle()?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(forkMembers()).toHaveLength(0);
    expect(container.querySelector("[data-testid='transcripts-fork-group']")).toBeTruthy();
    expect(container.textContent).not.toContain("DISCARDED REWOUND TURN");

    // Searching normally opens every group by default; an explicit collapse is
    // the reader's answer and survives the stream being re-derived under them.
    await typeEventSearch(container, "DISCARDED");
    expect(container.querySelector("[data-testid='transcripts-fork-group']")).toBeTruthy();
    expect(forkMembers()).toHaveLength(0);
    expect(container.textContent).not.toContain("DISCARDED REWOUND TURN");
  });

  // -------------------------------------------------------------------------
  // Whole-session branch map re-stamping (Project 031, item B1)
  // -------------------------------------------------------------------------

  /** A later active turn, so a NEW classification has somewhere to move to. */
  const laterTurn = {
    id: "user-3",
    session_id: "session-1",
    seq: 7,
    type: "user_message" as const,
    payload: { _summary: true, text: "LATER TURN SEVEN" },
    payload_mode: "summary" as const,
    occurred_at: "2026-06-02T12:00:08Z",
    ingested_at: "2026-06-02T12:00:09Z",
    branch: "active" as const,
  };

  /** The accumulated page, stamped by whatever classification was current. */
  function mockStampedPage(branchVersion: string) {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [...branchedEvents, laterTurn],
        next_after_seq: null,
        branching: "computed",
        forks: FORK_INVENTORY,
        branch_version: branchVersion,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);
  }

  function forkGroupText(): string {
    return (
      container.querySelector("[data-testid='transcripts-fork-group']")?.textContent ?? ""
    );
  }

  it("re-stamps retained events when the classification version changes", async () => {
    // A rewind that lands mid-read re-walks the lineage: what was abandoned is
    // now active and vice versa. The per-page stamps the reader already
    // collected describe a session shape that no longer exists.
    mockStampedPage("v1");

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    expect(forkGroupText()).toContain("#2–#3");
    expect(container.textContent).not.toContain("DISCARDED REWOUND TURN");
    const listBefore = container.querySelector("[data-testid='transcripts-event-list']");

    // New version, whole-session map: only seq 7 is abandoned now.
    mockStampedPage("v2");
    mockBranchMap({
      branching: "computed",
      branch_version: "v2",
      abandoned: [{ seq: 7, fork_id: "fork-b" }],
    });
    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    // Seq 2/3 are ordinary conversation again — the stale abandoned stamp is
    // CLEARED, not just supplemented.
    expect(container.textContent).toContain("DISCARDED REWOUND TURN");
    expect(container.textContent).toContain("ALSO DISCARDED");
    // ...and the newly abandoned seq 7 is behind the fork group.
    expect(forkGroupText()).toContain("#7–#7");
    expect(container.textContent).not.toContain("LATER TURN SEVEN");
    // No remount: the same list node, so no scroll reset and no reload.
    expect(container.querySelector("[data-testid='transcripts-event-list']")).toBe(
      listBefore,
    );
  });

  it("keeps the per-page stamps when the branch map fails to load", async () => {
    mockStampedPage("v1");
    mockBranchMap(undefined, { status: 500, message: "boom" });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    // Exactly the un-mapped rendering: the stream never blanks on a map error.
    expect(forkGroupText()).toContain("Rewound branch · 2 events · #2–#3");
    expect(container.textContent).not.toContain("DISCARDED REWOUND TURN");
    expect(container.textContent).toContain("LATER TURN SEVEN");
  });

  it("applies positive marks only from a truncated branch map", async () => {
    // Once the abandoned list was clipped, absence stops meaning active, so a
    // stamp the map does not mention must survive.
    mockStampedPage("v2");
    mockBranchMap({
      branching: "computed",
      branch_version: "v2",
      abandoned: [{ seq: 7, fork_id: "fork-b" }],
      truncated: true,
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(container.textContent).not.toContain("LATER TURN SEVEN");
    expect(container.textContent).not.toContain("DISCARDED REWOUND TURN");
    const groups = container.querySelectorAll("[data-testid='transcripts-fork-group']");
    expect(groups).toHaveLength(2);
  });

  it("keeps the per-page stamps when the payload carries no version", async () => {
    mockBranchedEvents("computed", FORK_INVENTORY);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    // Empty version: an older backend or a tool with no lineage. The map is
    // still asked for — it is keyed on the session, not the version — and
    // with none loaded the rendering is byte-for-byte what it was before B1.
    expect(useTelemetrySessionBranchesMock).toHaveBeenLastCalledWith(
      "session-1",
      expect.objectContaining({ live: expect.any(Boolean) }),
    );
    expect(forkGroupText()).toContain("Rewound branch · 2 events · #2–#3");
  });

  it("re-stamps when only the branch map moves, with the events page frozen", async () => {
    // The trigger that has to work on its own. `useTelemetryEvents` does not
    // revalidate on focus and has no refresh interval, and a session that fits
    // in one page renders no "Load more" button — so if the map only refetched
    // when an event page reported a new version, a rewind on a live session
    // would never surface at all.
    mockStampedPage("v1");
    mockBranchMap({
      branching: "computed",
      branch_version: "v1",
      abandoned: [{ seq: 2, fork_id: "fork-a" }, { seq: 3, fork_id: "fork-a" }],
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    expect(forkGroupText()).toContain("#2–#3");
    expect(container.textContent).toContain("LATER TURN SEVEN");

    // The events hook does not move at all. Only the poll landed.
    mockBranchMap({
      branching: "computed",
      branch_version: "v2",
      abandoned: [{ seq: 7, fork_id: "fork-b" }],
    });
    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(forkGroupText()).toContain("#7–#7");
    expect(container.textContent).not.toContain("LATER TURN SEVEN");
    expect(container.textContent).toContain("DISCARDED REWOUND TURN");
  });

  it("asks the branch map to refresh once when a page names a newer version", async () => {
    mockStampedPage("v2");
    mockBranchMap({
      branching: "computed",
      branch_version: "v1",
      abandoned: [{ seq: 2, fork_id: "fork-a" }, { seq: 3, fork_id: "fork-a" }],
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    expect(branchMapMutate).toHaveBeenCalledTimes(1);

    // Re-rendering against the same pair must NOT ask again: the backend can
    // legitimately keep serving v1 from its 30s classification cache, and a
    // refresh-per-render would be an unbounded loop.
    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    expect(branchMapMutate).toHaveBeenCalledTimes(1);
  });

  it("keeps the re-stamped classification while a Load more is in flight", async () => {
    // `useTelemetryEvents` has no `keepPreviousData`, so `data` is `undefined`
    // for the whole duration of a page fetch. Deriving the branch map's key
    // from it meant the map — and the corrected stamps with it — withdrew
    // exactly while the page that might reveal a rewind was loading: fork
    // groups dissolved and re-formed, and `focusedIndex` (an index into the
    // flattened rows) pointed at a different row for the duration.
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [...branchedEvents, laterTurn],
        next_after_seq: 7,
        branching: "computed",
        forks: FORK_INVENTORY,
        branch_version: "v2",
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);
    mockBranchMap({
      branching: "computed",
      branch_version: "v2",
      abandoned: [{ seq: 7, fork_id: "fork-b" }],
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    expect(forkGroupText()).toContain("#7–#7");
    expect(container.textContent).toContain("DISCARDED REWOUND TURN");

    // Click "Load more": the current page folds into `pages` and the hook
    // re-keys, so it reports `data: undefined` until the next page lands.
    const loadMore = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Load more"),
    );
    expect(loadMore).toBeTruthy();
    useTelemetryEventsMock.mockReturnValue({
      data: undefined,
      error: undefined,
      isLoading: true,
      isValidating: true,
      mutate: vi.fn(),
    } as unknown as ReturnType<typeof useTelemetryEvents>);
    await act(async () => {
      loadMore!.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    // The corrected stamps survive the in-flight page.
    expect(forkGroupText()).toContain("#7–#7");
    expect(container.textContent).toContain("DISCARDED REWOUND TURN");
    expect(container.textContent).not.toContain("LATER TURN SEVEN");
    // ...and the map is still being asked for with the same input. Deriving
    // that input from `data` is what nulled the key mid-fetch; this is the
    // page-level half of the guard whose hook-level half lives in
    // `payload-routes.test.ts` ("keys the whole-session branch map on the
    // session alone").
    expect(useTelemetrySessionBranchesMock).toHaveBeenLastCalledWith(
      "session-1",
      expect.objectContaining({ live: expect.any(Boolean) }),
    );
  });

  it("keeps fork grouping off across a Load more when the walk is unavailable", async () => {
    // The same withdrawal, on the path where no map ever loads: `branching`
    // read from `data` alone goes undefined for the duration of the fetch, and
    // `groupForks` defaults to TRUE — so a session whose lineage walk is
    // unavailable sprouts fork groups mid-fetch and loses them again.
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [...branchedEvents, laterTurn],
        next_after_seq: 7,
        branching: "unavailable",
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);
    mockBranchMap(undefined);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    expect(container.querySelector("[data-testid='transcripts-fork-group']")).toBeNull();
    expect(container.textContent).toContain("DISCARDED REWOUND TURN");

    const loadMore = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Load more"),
    );
    useTelemetryEventsMock.mockReturnValue({
      data: undefined,
      error: undefined,
      isLoading: true,
      isValidating: true,
      mutate: vi.fn(),
    } as unknown as ReturnType<typeof useTelemetryEvents>);
    await act(async () => {
      loadMore!.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(container.querySelector("[data-testid='transcripts-fork-group']")).toBeNull();
    expect(container.textContent).toContain("DISCARDED REWOUND TURN");
  });

  for (const status of ["unavailable", "degraded"] as const) {
    it(`ignores a branch map whose own walk is ${status}`, async () => {
      // The route's degrade path is HTTP 200 with an EMPTY abandoned list and
      // `truncated:false` — field for field indistinguishable from "the walk
      // ran and nothing is abandoned". Read as the latter it does not merely
      // fail to help: it CLEARS stamps the events page got right, so two
      // discarded turns come back as ordinary conversation, the fork frame
      // around them disappears, and nothing on the page says so.
      mockStampedPage("v1");
      mockBranchMap({
        branching: status,
        branch_version: "",
        abandoned: [],
        truncated: false,
      });

      await act(async () => {
        root.render(<TranscriptDetailPage />);
      });

      expect(forkGroupText()).toContain("Rewound branch · 2 events · #2–#3");
      expect(container.textContent).not.toContain("DISCARDED REWOUND TURN");
      expect(container.textContent).toContain("LATER TURN SEVEN");
    });
  }

  it("does not put an older classification back over newer page stamps", async () => {
    // Two processes can hold different cached classifications of one session,
    // so the map can answer with one the events page has already moved past.
    // `branch_classified_at` is what orders them: these stamps were computed
    // LATER, so for the rows this page delivered they win, and the map must
    // not reinstate the pre-rewind shape over them.
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          ...branchedEvents.map((event) => ({
            ...event,
            branch: "active" as const,
            fork_id: undefined,
          })),
          { ...laterTurn, branch: "abandoned" as const, fork_id: "fork-b" },
        ],
        next_after_seq: null,
        branching: "computed",
        forks: [{ fork_id: "fork-b", start_seq: 7, end_seq: 7, event_count: 1, rejoin_seq: 7 }],
        branch_version: "v2",
        branch_classified_at: 2_000,
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);
    mockBranchMap({
      branching: "computed",
      branch_version: "v1",
      branch_classified_at: 1_000,
      abandoned: [
        { seq: 2, fork_id: "fork-a" },
        { seq: 3, fork_id: "fork-a" },
      ],
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(forkGroupText()).toContain("#7–#7");
    expect(container.textContent).not.toContain("LATER TURN SEVEN");
    expect(container.textContent).toContain("DISCARDED REWOUND TURN");
  });

  it("drops the focused row when a new classification reshapes the stream", async () => {
    // `focusedIndex` is an index into the flattened virtual rows, and a
    // re-stamp is a reshape like any other: rows above the cursor collapse
    // into a fork header and every index after them means something else.
    mockStampedPage("v1");
    mockBranchMap({
      branching: "computed",
      branch_version: "v1",
      branch_classified_at: 1_000,
      abandoned: [],
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    const eventRows = () => [
      ...container.querySelectorAll<HTMLElement>("[data-testid='transcripts-event-row']"),
    ];
    expect(container.querySelector("[data-testid='transcripts-fork-group']")).toBeNull();
    expect(eventRows()).toHaveLength(5);

    // Park the cursor on the LAST row.
    await act(async () => {
      eventRows()[4].dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(eventRows()[4].getAttribute("tabindex")).toBe("0");

    // A poll reclassifies seqs 1–3 as abandoned. Three rows above the cursor
    // collapse into one header, so index 4 is now past the end.
    mockBranchMap({
      branching: "computed",
      branch_version: "v2",
      branch_classified_at: 2_000,
      abandoned: [
        { seq: 1, fork_id: "fork-a" },
        { seq: 2, fork_id: "fork-a" },
        { seq: 3, fork_id: "fork-a" },
      ],
    });
    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(eventRows()).toHaveLength(2);
    // Without the reset the roving tabindex points past the end: no row is
    // tabbable at all, `aria-selected` is on nothing, and the next ArrowUp
    // targets an index that still does not exist, so it moves nothing.
    expect(
      container.querySelectorAll("[role='option'] [tabindex='0']"),
    ).toHaveLength(1);
    expect(container.querySelectorAll("[aria-selected='true']")).toHaveLength(0);
  });

  // -------------------------------------------------------------------------
  // Virtualization, keyboard navigation, deep links and retry (Project 031, B2)
  // -------------------------------------------------------------------------

  const messageEvent = (
    seq: number,
  ): NonNullable<ReturnType<typeof useTelemetryEvents>["data"]>["events"][number] => ({
    id: `event-${seq}`,
    session_id: "session-1",
    seq,
    type: "user_message",
    payload: { _summary: true, text: `Prompt number ${seq}.` },
    payload_mode: "summary",
    occurred_at: "2026-06-02T12:01:00Z",
    ingested_at: "2026-06-02T12:01:01Z",
  });

  function mockEvents(
    events: NonNullable<ReturnType<typeof useTelemetryEvents>["data"]>["events"],
    nextAfterSeq: number | null = null,
    mutate = vi.fn(),
  ) {
    useTelemetryEventsMock.mockReturnValue({
      data: { events, next_after_seq: nextAfterSeq },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate,
    } as ReturnType<typeof useTelemetryEvents>);
    return mutate;
  }

  function rows(): HTMLElement[] {
    return [...container.querySelectorAll<HTMLElement>(
      "[data-testid='transcripts-event-row']",
    )];
  }

  async function pressKey(target: Element | null, key: string): Promise<void> {
    await act(async () => {
      target?.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
    });
  }

  it("renders only a window of rows for a thousand loaded events", async () => {
    mockEvents(Array.from({ length: 1000 }, (_, i) => messageEvent(i + 1)));

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const rendered = rows();
    // Bounded window, not the whole stream. The exact count depends on the
    // assumed viewport and overscan; what matters is the order of magnitude.
    expect(rendered.length).toBeGreaterThan(0);
    expect(rendered.length).toBeLessThan(100);
    // The top of the stream is still what the reader sees first.
    expect(rendered[0]?.textContent).toContain("Prompt number 1.");
    // The filter strip still counts every loaded event, not just rendered ones.
    expect(
      [...container.querySelectorAll("button")].find((b) =>
        b.textContent?.startsWith("All"),
      )?.textContent,
    ).toContain("1000");
  });

  it("moves the selection with arrow keys and opens the inspector on Enter", async () => {
    mockEvents([messageEvent(1), messageEvent(2), messageEvent(3)]);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const list = container.querySelector("[data-testid='transcripts-event-list']");
    expect(list).toBeTruthy();
    // Roving tabindex: only the first row is in the tab order to start with.
    expect(rows().map((row) => row.tabIndex)).toEqual([0, -1, -1]);

    // The first ArrowDown claims the initial row rather than skipping it.
    await pressKey(list, "ArrowDown");
    expect(rows().map((row) => row.tabIndex)).toEqual([0, -1, -1]);
    expect(document.activeElement).toBe(rows()[0]);

    await pressKey(list, "ArrowDown");
    expect(rows().map((row) => row.tabIndex)).toEqual([-1, 0, -1]);
    expect(document.activeElement).toBe(rows()[1]);

    await pressKey(list, "ArrowDown");
    expect(document.activeElement).toBe(rows()[2]);
    await pressKey(list, "ArrowUp");
    expect(document.activeElement).toBe(rows()[1]);

    expect(container.querySelector("[data-testid='transcripts-event-inspector']")).toBeNull();
    await pressKey(rows()[1], "Enter");
    expect(container.querySelector("[data-testid='transcripts-event-inspector']")).toBeTruthy();
    expect(useTelemetryEventPayloadMock).toHaveBeenCalledWith("session-1", 2, true);
  });

  // -------------------------------------------------------------------------
  // Keyboard reachability under virtualization (Project 031, B2)
  // -------------------------------------------------------------------------

  it("keeps the stream reachable by Tab after scrolling past row 0", async () => {
    // With a roving tabindex anchored at index 0, any real scroll unmounts the
    // only tabbable row and Tab skips the entire stream — there is then no way
    // to reach the arrow-key handler at all. Two things have to hold: the
    // container is focusable in its own right, and the roving anchor follows
    // the first *rendered* row rather than a hard-coded 0.
    mockEvents(Array.from({ length: 500 }, (_, i) => messageEvent(i + 1)));

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const list = container.querySelector<HTMLElement>(
      "[data-testid='transcripts-event-list']",
    );
    expect(list).toBeTruthy();
    // Composite-widget semantics: without a role, `aria-label` on a generic
    // div is not exposed to assistive tech at all.
    expect(list?.getAttribute("role")).toBe("listbox");
    expect(list?.tabIndex).toBe(0);
    expect(list?.getAttribute("aria-label")).toBe("Event stream");

    // Virtualization really is dropping rows, or this test proves nothing.
    expect(rows().length).toBeLessThan(500);

    await act(async () => {
      if (list) {
        list.scrollTop = 6000;
        list.dispatchEvent(new Event("scroll", { bubbles: true }));
      }
    });

    // Index 0 is unmounted now.
    expect(rows()[0]?.textContent).not.toContain("Prompt number 1.");
    // ...but exactly one MOUNTED row still carries the roving tabindex, so Tab
    // lands inside the stream instead of skipping it entirely.
    const tabbable = rows().filter((row) => row.tabIndex === 0);
    expect(tabbable).toHaveLength(1);
    expect(rows()[0]).toBe(tabbable[0]);

    // And the container itself can take DOM focus at this scroll offset, which
    // is what makes `handleListKeyDown` reachable at all when the roving row
    // is off-screen. (Row-level scroll-back on ArrowDown is covered by the
    // Home/End tests, which run on a fully-mounted list.)
    await act(async () => {
      list?.focus();
    });
    expect(document.activeElement).toBe(list);
  });

  it("marks the focused row as the active descendant of the listbox", async () => {
    mockEvents([messageEvent(1), messageEvent(2), messageEvent(3)]);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const list = container.querySelector<HTMLElement>(
      "[data-testid='transcripts-event-list']",
    );
    expect(list?.getAttribute("aria-activedescendant")).toBeNull();

    await pressKey(list, "ArrowDown");
    await pressKey(list, "ArrowDown");

    const active = list?.getAttribute("aria-activedescendant");
    expect(active).toBeTruthy();
    const option = active ? document.getElementById(active) : null;
    expect(option?.getAttribute("role")).toBe("option");
    expect(option?.getAttribute("aria-selected")).toBe("true");
    expect(option?.contains(rows()[1] ?? null)).toBe(true);
  });

  it("does not steal focus from the search field when the stream re-derives", async () => {
    // The bug: `useRovingFocus` focused from an effect keyed on `focused`, so
    // it fired on MOUNT. Clicking a row set `focusedIndex`; the first keystroke
    // in the search field re-derived the stream, changed the item kind at that
    // index, remounted the row — and the row grabbed focus off the input. The
    // rest of the word was lost and a Space in it opened the inspector.
    mockEvents([messageEvent(1), messageEvent(2), messageEvent(3)]);
    mockSessionSearch(undefined);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    await act(async () => {
      rows()[1]?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    const input = container.querySelector<HTMLInputElement>(
      "[data-testid='transcripts-event-search']",
    );
    expect(input).toBeTruthy();
    await act(async () => {
      input?.focus();
    });
    expect(document.activeElement).toBe(input);

    await typeEventSearch(container, "P");
    expect(document.activeElement).toBe(input);
    await typeEventSearch(container, "Prompt");
    expect(document.activeElement).toBe(input);
    // The keystrokes also must not have activated a row: the inspector is
    // still showing the event the reader clicked, not one a stolen Space
    // opened underneath them.
    expect(useTelemetryEventPayloadMock).toHaveBeenLastCalledWith("session-1", 2, true);
  });

  it("jumps to the first and last row with Home and End", async () => {
    mockEvents([messageEvent(1), messageEvent(2), messageEvent(3)]);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const list = container.querySelector("[data-testid='transcripts-event-list']");
    await pressKey(list, "End");
    expect(rows().map((row) => row.tabIndex)).toEqual([-1, -1, 0]);
    expect(document.activeElement).toBe(rows()[2]);

    await pressKey(list, "Home");
    expect(rows().map((row) => row.tabIndex)).toEqual([0, -1, -1]);
    expect(document.activeElement).toBe(rows()[0]);
  });

  it("opens the inspector on Space", async () => {
    mockEvents([messageEvent(1)]);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    await pressKey(rows()[0], " ");
    expect(container.querySelector("[data-testid='transcripts-event-inspector']")).toBeTruthy();
  });

  it("selects the event named by a ?seq= deep link", async () => {
    mockSearchParams = "view=events&seq=3";
    mockEvents([messageEvent(1), messageEvent(2), messageEvent(3)]);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(container.querySelector("[data-testid='transcripts-event-inspector']")).toBeTruthy();
    expect(useTelemetryEventPayloadMock).toHaveBeenCalledWith("session-1", 3, true);
  });

  it("loads a window around a ?seq= deep link outside the loaded pages", async () => {
    // Previously a silent no-op: the lookup missed, the reader landed at the
    // top of the stream with no inspector and no hint the link named
    // anything, and the only way through was ~21 "Load more" clicks. The same
    // seq reached via a search hit already worked.
    mockSearchParams = "view=events&seq=999";
    mockEvents([messageEvent(1), messageEvent(2)]);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith("session-1", {
      afterSeq: 948,
      limit: 200,
      payloadMode: "summary",
      toolClass: undefined,
    });
    const banner = container.querySelector("[data-testid='transcripts-window-anchor']");
    expect(banner?.textContent).toContain("Showing events around #999");
  });

  it("opens the deep-linked event once its window arrives", async () => {
    mockSearchParams = "view=events&seq=999";
    mockEvents([messageEvent(1), messageEvent(2)]);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    mockEvents([messageEvent(998), messageEvent(999), messageEvent(1000)]);
    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(
      container.querySelector("[data-testid='transcripts-event-inspector']"),
    ).toBeTruthy();
    expect(useTelemetryEventPayloadMock).toHaveBeenCalledWith("session-1", 999, true);
  });

  it("refetches a deep-link window only once when the seq does not exist", async () => {
    // The refetch changes `events`, which re-runs the resolver. Without the
    // once-guard a seq that is not in the session at all loops forever.
    mockSearchParams = "view=events&seq=999";
    mockEvents([messageEvent(1), messageEvent(2)]);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    mockEvents([messageEvent(948), messageEvent(949)]);
    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    const afterFirst = useTelemetryEventsMock.mock.calls.length;
    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const windowCalls = useTelemetryEventsMock.mock.calls.filter(
      (call) => call[1]?.afterSeq === 948,
    );
    expect(windowCalls.length).toBeGreaterThan(0);
    // No runaway: re-rendering does not keep issuing new distinct windows.
    expect(useTelemetryEventsMock.mock.calls.length).toBeLessThanOrEqual(afterFirst + 2);
  });

  it("keeps a ?seq= deep link closed once the reader dismisses it", async () => {
    mockSearchParams = "view=events&seq=2";
    mockEvents([messageEvent(1), messageEvent(2)]);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    const inspector = container.querySelector("[data-testid='transcripts-event-inspector']");
    expect(inspector).toBeTruthy();

    // The close control is the icon-only button in the inspector header.
    const close = inspector?.querySelector("button");
    expect(close).toBeTruthy();
    await act(async () => {
      close?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(container.querySelector("[data-testid='transcripts-event-inspector']")).toBeNull();
  });

  it("appends the next page when Load more is clicked", async () => {
    mockEvents([messageEvent(1), messageEvent(2)], 2);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    expect(rows()).toHaveLength(2);

    const loadMore = [...container.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("Load more"),
    );
    expect(loadMore).toBeTruthy();

    // The next SWR key returns the following page; the reader accumulates both.
    mockEvents([messageEvent(3), messageEvent(4)], null);
    await act(async () => {
      loadMore?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    const text = rows().map((row) => row.textContent ?? "");
    expect(text).toHaveLength(4);
    // Accumulated in seq order, page one before page two.
    expect(text.map((t, i) => t.includes(`Prompt number ${i + 1}.`))).toEqual([
      true,
      true,
      true,
      true,
    ]);
  });

  // -------------------------------------------------------------------------
  // Server-side in-session search: jump-to-hit and load-around (Project 031, B3)
  // -------------------------------------------------------------------------

  function panel(): HTMLElement | null {
    return container.querySelector("[data-testid='transcripts-session-search-panel']");
  }

  function hitRows(): HTMLElement[] {
    return [
      ...container.querySelectorAll<HTMLElement>(
        "[data-testid='transcripts-session-search-hit']",
      ),
    ];
  }

  async function click(element: Element | null | undefined): Promise<void> {
    await act(async () => {
      element?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
  }

  it("lists session-wide hits with the snippet marked at the server offset", async () => {
    mockEvents([messageEvent(1), messageEvent(2)]);
    mockSessionSearch({
      // Note both snippets contain "needle" at an index the client would find
      // *first*; the server offset points at a later occurrence, and the panel
      // must trust the server rather than re-searching.
      hits: [
        searchHit(2, "needle here and needle there", 16),
        searchHit(900, "truncated tail with needle", 20),
      ],
      next_after_seq: null,
      scan: "complete",
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "needle");

    expect(panel()).toBeTruthy();
    expect(panel()?.textContent).toContain("2 matches in the full session");
    const listed = hitRows();
    expect(listed).toHaveLength(2);
    expect(listed[0]?.textContent).toContain("#2");
    expect(listed[1]?.textContent).toContain("#900");
    // Only the loaded seq is flagged as already in the window.
    expect(listed.map((row) => row.dataset.loaded)).toEqual(["true", "false"]);
    // The mark starts at `snippet_offset`, not at the first match in the string.
    const marks = [...(panel()?.querySelectorAll("mark") ?? [])];
    expect(marks.map((mark) => mark.textContent)).toEqual(["needle", "needle"]);
    expect(
      listed[0]?.querySelector("mark")?.previousSibling?.textContent,
    ).toBe("needle here and ");
  });

  it("renders the snippet unmarked when the server has no offset for it", async () => {
    mockEvents([messageEvent(1)]);
    mockSessionSearch({
      hits: [searchHit(4, "matched somewhere we cannot point at", -1)],
      next_after_seq: null,
      scan: "complete",
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "needle");

    expect(hitRows()[0]?.textContent).toContain("matched somewhere we cannot point at");
    expect(panel()?.querySelector("mark")).toBeNull();
  });

  it("marks the server-reported run length, not the raw query length", async () => {
    // The backend locates the needle in a WHITESPACE-COLLAPSED snippet, so
    // "foo  bar" matches the 7-unit run "foo bar". Marking `query.length` = 8
    // swallowed the character after the match.
    mockEvents([messageEvent(1)]);
    mockSessionSearch({
      hits: [{ ...searchHit(4, "xx foo bar YY", 3), match_length: 7 }],
      next_after_seq: null,
      scan: "complete",
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "foo  bar");

    expect(panel()?.querySelector("mark")?.textContent).toBe("foo bar");
  });

  it("marks emoji-prefixed snippets at the UTF-16 offset the server reports", async () => {
    // `snippet_offset` is in UTF-16 code units because `String.slice` is.
    // Each astral character before the match costs one extra unit, so a
    // code-point offset renders the mark short and mid-word.
    const snippet = "🎉🎉🎉🎉🎉 result: foobar tail";
    // `indexOf` IS the UTF-16 offset (19). The Python code-point index is 14,
    // five short — one per astral character — which is what the server used
    // to send and what would render the mark as "ult: f".
    const utf16Offset = snippet.indexOf("foobar");
    const codePointOffset = [...snippet].indexOf("f");
    expect(utf16Offset).toBe(codePointOffset + 5);

    mockEvents([messageEvent(1)]);
    mockSessionSearch({
      hits: [{ ...searchHit(4, snippet, utf16Offset), match_length: 6 }],
      next_after_seq: null,
      scan: "complete",
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "foobar");

    expect(panel()?.querySelector("mark")?.textContent).toBe("foobar");
    // The offset the old server would have sent lands mid-word.
    expect(snippet.slice(codePointOffset, codePointOffset + 6)).not.toBe("foobar");
  });

  it("says the scan stopped early and offers a retry when it timed out", async () => {
    mockEvents([messageEvent(1)]);
    const retry = vi.fn();
    mockSessionSearch(
      {
        hits: [searchHit(2, "partial needle", 8)],
        next_after_seq: null,
        scan: "timed_out",
      },
      retry,
    );

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "needle");

    const notice = container.querySelector(
      "[data-testid='transcripts-session-search-timeout']",
    );
    expect(notice).toBeTruthy();
    expect(notice?.textContent).toContain("narrow your search");
    // The count must not read as complete either.
    expect(panel()?.textContent).toContain("1 match in the full session so far");

    globalMutate.mockClear();
    await click(
      container.querySelector("[data-testid='transcripts-session-search-retry']"),
    );
    // Already on page 1: the bound mutate is the one fetch. Revalidating the
    // same key by name as well scanned the session twice per Retry.
    expect(retry).toHaveBeenCalledTimes(1);
    expect(retry).toHaveBeenCalledWith(undefined, { revalidate: true });
    expect(globalMutate).not.toHaveBeenCalled();
  });

  it("retries a later timed-out page against the page-1 key, by name", async () => {
    mockEvents([messageEvent(1)]);
    const mutate = vi.fn();
    useTelemetrySessionEventSearchMock.mockImplementation(
      (_id, _q, opts) =>
        ({
          data:
            opts?.afterSeq === 40
              ? { hits: [], next_after_seq: null, scan: "timed_out" }
              : { hits: [searchHit(2, "needle here", 0)], next_after_seq: 40, scan: "partial" },
          error: undefined,
          isLoading: false,
          isValidating: false,
          mutate,
        }) as ReturnType<typeof useTelemetrySessionEventSearch>,
    );

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "needle");
    await click(
      container.querySelector("[data-testid='transcripts-session-search-load-more']"),
    );
    globalMutate.mockClear();
    await click(
      container.querySelector("[data-testid='transcripts-session-search-retry']"),
    );

    // Retry resets the accumulator to page 1, so it must revalidate the
    // PAGE-1 key by name — the bound `mutate` points at page 2, and
    // `dedupingInterval: 8000` would otherwise serve a cached page 1 straight
    // back, clearing the timeout notice with nothing re-scanned.
    expect(globalMutate).toHaveBeenCalledTimes(1);
    const [key, data, opts] = globalMutate.mock.calls[0] as [string, unknown, unknown];
    expect(key).toContain("/api/proxy/telemetry/sessions/session-1/search?");
    expect(key).not.toContain("after_seq=");
    expect(key).toContain("q=needle");
    expect(data).toBeUndefined();
    expect(opts).toEqual({ revalidate: true });
    expect(mutate).not.toHaveBeenCalled();
  });

  it("never claims the full session while the next page is loading", async () => {
    mockEvents([messageEvent(1)]);
    useTelemetrySessionEventSearchMock.mockImplementation(
      (_id, _q, opts) =>
        ({
          // Page 2's key has no data while it loads.
          data:
            opts?.afterSeq === 40
              ? undefined
              : { hits: [searchHit(2, "needle here", 0)], next_after_seq: 40, scan: "complete" },
          error: undefined,
          isLoading: opts?.afterSeq === 40,
          isValidating: false,
          mutate: vi.fn(),
        }) as ReturnType<typeof useTelemetrySessionEventSearch>,
    );

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "needle");
    await click(
      container.querySelector("[data-testid='transcripts-session-search-load-more']"),
    );

    expect(panel()?.textContent).toContain("1 match in the full session so far");
    const loading = container.querySelector(
      "[data-testid='transcripts-session-search-loading-more']",
    );
    expect(loading?.hasAttribute("disabled")).toBe(true);
    expect(
      container.querySelector("[data-testid='transcripts-session-search-load-more']"),
    ).toBeNull();
  });

  it("never claims the full session over events a cursor left unscanned", async () => {
    // The tail scan stops at its batch or time bound with `scan: "partial"`
    // and a cursor. Read as complete, a zero-hit page said "0 matches in the
    // full session" right above a Load more button.
    mockEvents([messageEvent(1)]);
    mockSessionSearch({ hits: [], next_after_seq: 2000, scan: "partial" });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "needle");

    expect(panel()?.textContent).toContain("0 matches in the full session so far");
    expect(
      container.querySelector("[data-testid='transcripts-session-search-load-more']"),
    ).toBeTruthy();
    // Not a timeout: no "narrow your search" notice.
    expect(
      container.querySelector("[data-testid='transcripts-session-search-timeout']"),
    ).toBeNull();
  });

  it("says so far for any page that hands back a cursor", async () => {
    mockEvents([messageEvent(1)]);
    mockSessionSearch({
      hits: [searchHit(2, "needle here", 0)],
      next_after_seq: 2,
      scan: "complete",
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "needle");

    expect(panel()?.textContent).toContain("1 match in the full session so far");
  });

  it("debounces the session-wide search instead of scanning per keystroke", async () => {
    // Each distinct query is a new SWR key and an unindexed
    // `payload::text ILIKE` scan over the whole session under a 5s statement
    // timeout, none of them aborted when the key changes. Un-debounced, typing
    // one 14-character word fires 13 of them and holds 13 pool connections.
    mockEvents([messageEvent(1)]);
    mockSessionSearch({ hits: [], next_after_seq: null, scan: "complete" });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    useTelemetrySessionEventSearchMock.mockClear();
    for (const prefix of ["ne", "nee", "need", "needl", "needle"]) {
      await typeEventSearch(container, prefix, { settle: false });
    }

    // Mid-flight: the in-page filter has already reacted, but nothing has been
    // asked of the server for any intermediate prefix.
    const queriedBeforeSettle = useTelemetrySessionEventSearchMock.mock.calls
      .map((call) => call[1])
      .filter((q): q is string => typeof q === "string" && q.length >= 2);
    expect(queriedBeforeSettle).not.toContain("nee");
    expect(queriedBeforeSettle).not.toContain("needl");

    await flushSearchDebounce();

    // Only the settled query reaches the panel.
    const queried = new Set(
      useTelemetrySessionEventSearchMock.mock.calls
        .map((call) => call[1])
        .filter((q): q is string => typeof q === "string" && q.length >= 2),
    );
    expect([...queried]).toEqual(["needle"]);
  });

  it("clears a tool-class filter that would hide the hit being jumped to", async () => {
    // The search endpoint has no tool-class parameter, so a hit can name an
    // event the current filter excludes. Keeping the filter refetched the
    // window with `tool_class=…`, the hit never came back in it, and the click
    // did nothing except lose the reader's place.
    mockEvents([messageEvent(1), messageEvent(2)], 2);
    mockSessionSearch({
      hits: [searchHit(900, "needle far away", 0)],
      next_after_seq: null,
      scan: "complete",
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    const shell = [...container.querySelectorAll<HTMLElement>("button")].find((b) =>
      b.textContent?.toLowerCase().startsWith("shell"),
    );
    expect(shell).toBeTruthy();
    await click(shell);
    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith(
      "session-1",
      expect.objectContaining({ toolClass: "shell" }),
    );

    await typeEventSearch(container, "needle");
    await click(hitRows()[0]);

    // The window refetch is unfiltered, so the hit can actually arrive in it.
    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith(
      "session-1",
      expect.objectContaining({ afterSeq: 849, toolClass: undefined }),
    );
  });

  it("scrolls to and opens a hit that is already in the loaded window", async () => {
    mockEvents([messageEvent(1), messageEvent(2), messageEvent(3)]);
    mockSessionSearch({
      hits: [searchHit(2, "needle in prompt two", 0)],
      next_after_seq: null,
      scan: "complete",
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "needle");
    await click(hitRows()[0]);

    expect(
      container.querySelector("[data-testid='transcripts-event-inspector']"),
    ).toBeTruthy();
    expect(useTelemetryEventPayloadMock).toHaveBeenCalledWith("session-1", 2, true);
    // Still the in-page stream, not a refetched window.
    expect(container.querySelector("[data-testid='transcripts-window-anchor']")).toBeNull();
    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith("session-1", {
      afterSeq: undefined,
      limit: 200,
      payloadMode: "summary",
      toolClass: undefined,
    });
  });

  it("loads a window around a hit that is past the loaded pages", async () => {
    mockEvents([messageEvent(1), messageEvent(2)]);
    mockSessionSearch({
      hits: [searchHit(900, "needle far away", 0)],
      next_after_seq: null,
      scan: "complete",
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "needle");
    await click(hitRows()[0]);

    // ~50 events of context before the hit, and the page accumulator is reset
    // so the stream is the window rather than page 1 plus the window.
    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith("session-1", {
      afterSeq: 849,
      limit: 200,
      payloadMode: "summary",
      toolClass: undefined,
    });
    const banner = container.querySelector("[data-testid='transcripts-window-anchor']");
    expect(banner?.textContent).toContain("Showing events around #900");

    await click(
      container.querySelector("[data-testid='transcripts-window-anchor-reset']"),
    );
    expect(container.querySelector("[data-testid='transcripts-window-anchor']")).toBeNull();
    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith("session-1", {
      afterSeq: undefined,
      limit: 200,
      payloadMode: "summary",
      toolClass: undefined,
    });
  });

  it("opens the hit once the window around it arrives", async () => {
    mockEvents([messageEvent(1), messageEvent(2)]);
    mockSessionSearch({
      hits: [searchHit(900, "needle far away", 0)],
      next_after_seq: null,
      scan: "complete",
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "needle");
    await click(hitRows()[0]);

    // Nothing to open yet — the jumped-to seq is not in the stream.
    expect(container.querySelector("[data-testid='transcripts-event-inspector']")).toBeNull();

    // The window lands with the query STILL IN THE BOX. The in-page filter
    // matches the 500-char summary payload; the server matched the full one.
    // So the hit being followed can be one the filter rejects, and the jump
    // has to show it anyway.
    mockEvents([messageEvent(899), messageEvent(900), messageEvent(901)]);
    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(
      container.querySelector("[data-testid='transcripts-event-inspector']"),
    ).toBeTruthy();
    expect(useTelemetryEventPayloadMock).toHaveBeenCalledWith("session-1", 900, true);
  });

  it("shows a hit whose match is outside the summary the local filter sees", async () => {
    // The whole reason the server endpoint exists: the match lives past the
    // 500-char summary cutoff, so `eventMatchesQuery` on the loaded row is
    // false. Resolving the jump target through the FILTERED stream made such
    // a hit unopenable — the right page loaded and nothing visibly happened.
    mockEvents([messageEvent(1), messageEvent(2)]);
    mockSessionSearch({
      hits: [searchHit(900, "match beyond the summary", 0)],
      next_after_seq: null,
      scan: "complete",
    });

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "beyond");
    await click(hitRows()[0]);

    // The window arrives. No row's summary contains "beyond".
    mockEvents([messageEvent(899), messageEvent(900), messageEvent(901)]);
    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(
      container.querySelector("[data-testid='transcripts-event-inspector']"),
    ).toBeTruthy();
    expect(useTelemetryEventPayloadMock).toHaveBeenCalledWith("session-1", 900, true);
    // ...and the stream is not empty-stated, because the filter is suspended.
    expect(rows().length).toBeGreaterThan(0);
  });

  it("does not mount the session-wide panel for a one-character query", async () => {
    mockEvents([messageEvent(1)]);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });
    await typeEventSearch(container, "P");

    expect(panel()).toBeNull();
    // Without the panel the in-page counter keeps today's wording.
    expect(
      container.querySelector("[data-testid='transcripts-event-search-count']")?.textContent,
    ).toBe("1 match");
  });

  it("offers a working retry when the events request fails", async () => {
    const retry = vi.fn();
    useTelemetryEventsMock.mockReturnValue({
      data: undefined,
      error: Object.assign(new Error("Upstream unavailable"), { status: 503 }),
      isLoading: false,
      isValidating: false,
      mutate: retry,
    } as unknown as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(container.textContent).toContain("Upstream unavailable");
    const button = container.querySelector(
      "[data-testid='transcripts-events-error-retry']",
    );
    expect(button).toBeTruthy();

    await act(async () => {
      button?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it("offers a working retry when the session request fails with a non-404", async () => {
    const retry = vi.fn();
    useTelemetrySessionMock.mockReturnValue({
      data: undefined,
      error: Object.assign(new Error("Session lookup failed"), { status: 500 }),
      isLoading: false,
      isValidating: false,
      mutate: retry,
    } as unknown as ReturnType<typeof useTelemetrySession>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(container.textContent).toContain("Session lookup failed");
    const button = container.querySelector(
      "[data-testid='transcripts-session-error-retry']",
    );
    await act(async () => {
      button?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it("still shows the not-found state for a 404 session rather than a retry", async () => {
    useTelemetrySessionMock.mockReturnValue({
      data: undefined,
      error: Object.assign(new Error("Not found"), { status: 404 }),
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as unknown as ReturnType<typeof useTelemetrySession>);

    await act(async () => {
      root.render(<TranscriptDetailPage />);
    });

    expect(container.textContent).toContain("Session not found");
    expect(
      container.querySelector("[data-testid='transcripts-session-error-retry']"),
    ).toBeNull();
  });

  /*
   * The URL contract between the two views. `/transcripts/<id>` is the
   * conversation — a reader arriving at a session wants to read it — and the
   * daemon's-eye event stream lives at `?view=events`. Everything else in
   * this file pins the Events view, which is why its `beforeEach` sets that
   * parameter; these three are the router itself.
   */
  describe("view routing", () => {
    beforeEach(() => {
      useTelemetryEventsMock.mockReturnValue({
        data: { events: [toolCallEvent("event-1", 1, "Bash")], next_after_seq: null },
        error: undefined,
        isLoading: false,
        isValidating: false,
        mutate: vi.fn(),
      } as ReturnType<typeof useTelemetryEvents>);
    });

    async function renderPage() {
      await act(async () => {
        root.render(<TranscriptDetailPage />);
      });
    }

    it("renders the conversation with no view parameter", async () => {
      mockSearchParams = "";
      await renderPage();

      expect(
        container.querySelector("[data-testid='transcripts-conversation']"),
      ).toBeTruthy();
      expect(
        container.querySelector("[data-testid='transcripts-event-list']"),
      ).toBeNull();
    });

    it("renders the event stream at ?view=events", async () => {
      mockSearchParams = "view=events";
      await renderPage();

      expect(
        container.querySelector("[data-testid='transcripts-event-list']"),
      ).toBeTruthy();
      expect(
        container.querySelector("[data-testid='transcripts-conversation']"),
      ).toBeNull();
    });

    it("falls back to the conversation on an unknown view", async () => {
      // A typo is not a 404: the reader still gets the session.
      mockSearchParams = "view=bogus";
      await renderPage();

      expect(
        container.querySelector("[data-testid='transcripts-conversation']"),
      ).toBeTruthy();
      expect(
        container.querySelector("[data-testid='transcripts-event-list']"),
      ).toBeNull();
    });

    it("links back to the conversation from the event stream", async () => {
      mockSearchParams = "view=events";
      await renderPage();

      // The `next/link` mock at the top forwards only `href`/`className`, so
      // the link is found by its label rather than by its testid.
      const back = Array.from(container.querySelectorAll("a")).find(
        (node) => node.textContent === "Conversation",
      );
      expect(back?.getAttribute("href")).toBe("/transcripts/session-1");
    });

    it("carries a ?q= deep link into the conversation's search box", async () => {
      // `MessageSearchHitRow` on /transcripts links to
      // `<session>?q=<term>`. The Events view has always seeded its box from
      // it; making the conversation the default silently dropped the term,
      // so the hit the reader clicked arrived with an empty search and no
      // hits listed.
      mockSearchParams = "q=migration";
      await renderPage();

      const search = container.querySelector(
        "[data-testid='transcripts-conversation-search']",
      ) as HTMLInputElement | null;
      expect(search?.value).toBe("migration");
    });
  });
});

// `live` is what decides whether the branch map polls at all, and the page
// tests only assert that *a* boolean reaches the hook. These pin the rule
// itself, including the three "we cannot tell" cases, which all lean towards
// polling — the cheap direction to be wrong in.
describe("isSessionLive", () => {
  const now = new Date("2026-06-02T12:00:00Z").getTime();

  it("is live inside the 15-minute window", () => {
    expect(isSessionLive({ last_event_at: "2026-06-02T11:50:00Z" }, now)).toBe(true);
  });

  it("is not live once the window has passed", () => {
    expect(isSessionLive({ last_event_at: "2026-06-02T11:40:00Z" }, now)).toBe(false);
  });

  it("assumes live when the session records no last event", () => {
    expect(isSessionLive({ last_event_at: null }, now)).toBe(true);
  });

  it("assumes live when the timestamp is unparseable", () => {
    expect(isSessionLive({ last_event_at: "not-a-date" }, now)).toBe(true);
  });

  it("is not live with no session at all — there is nothing to poll for", () => {
    expect(isSessionLive(null, now)).toBe(false);
    expect(isSessionLive(undefined, now)).toBe(false);
  });
});
