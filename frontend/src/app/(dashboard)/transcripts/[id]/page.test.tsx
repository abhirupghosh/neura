import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import TranscriptDetailPage from "./page";
import {
  useTelemetryEventPayload,
  useTelemetryEvents,
  useTelemetrySession,
  useTelemetrySessionFiles,
  useTelemetrySessionMemory,
  useTelemetrySessionSpace,
  useTelemetryRepoSpace,
  useTelemetrySessionTree,
} from "@/lib/api/telemetry";

let mockParamsId = "session-1";

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: mockParamsId }),
  usePathname: () => `/transcripts/${mockParamsId}`,
  useSearchParams: () => new URLSearchParams(),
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
    useTelemetrySessionFiles: vi.fn(),
    useTelemetrySessionMemory: vi.fn(),
    useTelemetrySessionSpace: vi.fn(),
    useTelemetryRepoSpace: vi.fn(),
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

async function typeEventSearch(container: HTMLElement, value: string): Promise<void> {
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
}

describe("TranscriptDetailPage", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    mockParamsId = "session-1";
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
    } as ReturnType<typeof useTelemetrySessionFiles>);
    useTelemetrySessionMemoryMock.mockReturnValue({
      data: { files: [] },
      error: undefined,
      isLoading: false,
    } as ReturnType<typeof useTelemetrySessionMemory>);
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
    expect(
      container.querySelector("[data-testid='transcripts-event-search-count']")?.textContent,
    ).toBe("1 match");
    expect(useTelemetryEventsMock).toHaveBeenLastCalledWith("session-1", {
      afterSeq: undefined,
      limit: 200,
      payloadMode: "summary",
      toolClass: undefined,
    });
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

  it("labels human vs A2A user turns from speaker", async () => {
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
    expect(badges.map((badge) => badge.textContent)).toEqual(["human", "A2A"]);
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
    } as ReturnType<typeof useTelemetryEventPayload>);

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
    } as ReturnType<typeof useTelemetryEventPayload>);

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
});
