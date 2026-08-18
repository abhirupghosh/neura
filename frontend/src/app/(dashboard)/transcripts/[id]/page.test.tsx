import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import TranscriptDetailPage from "./page";
import {
  useTelemetryEventPayload,
  useTelemetryEvents,
  useTelemetrySession,
  useTelemetrySessionFiles,
  useTelemetrySessionTree,
} from "@/lib/api/telemetry";

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "session-1" }),
  usePathname: () => "/transcripts/session-1",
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
  };
});

const useTelemetryEventsMock = vi.mocked(useTelemetryEvents);
const useTelemetrySessionMock = vi.mocked(useTelemetrySession);
const useTelemetryEventPayloadMock = vi.mocked(useTelemetryEventPayload);
const useTelemetrySessionTreeMock = vi.mocked(useTelemetrySessionTree);
const useTelemetrySessionFilesMock = vi.mocked(useTelemetrySessionFiles);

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

describe("TranscriptDetailPage", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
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

    expect(container.textContent).toContain("Shell");
    expect(container.textContent).toContain("File read");
    expect(container.textContent).toContain("File edit");
    expect(container.textContent).toContain("File write");
    expect(container.textContent).toContain("Search");
    expect(container.textContent).toContain("Subagent");
    expect(container.textContent).toContain("Plan");
    expect(container.textContent).toContain("MCP");
    expect(container.textContent).toContain("Browser");
    expect(container.textContent).toContain("Network");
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
              name: "str_replace",
              input_summary: JSON.stringify({
                target_file: "src/neura/main.py",
                old_string: "foo",
                new_string: "bar",
              }),
            },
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

    expect(container.textContent).toContain("str_replace");
    expect(container.textContent).toContain("src/neura/main.py");
    expect(container.textContent).toContain("File edit");
  });
});
