import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import {
  useTelemetryEvents,
  useTelemetryEventPayload,
  useTelemetrySessionFiles,
  useTelemetrySessionTree,
} from "@/lib/api/telemetry";

import {
  EventInspector,
  SessionNetworkChrome,
  isChildSession,
  sessionHref,
} from "../session-chrome";

vi.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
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

vi.mock("@/lib/api/telemetry", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/telemetry")>(
    "@/lib/api/telemetry",
  );
  return {
    ...actual,
    useTelemetryEvents: vi.fn(),
    useTelemetryEventPayload: vi.fn(),
    useTelemetrySessionTree: vi.fn(),
    useTelemetrySessionFiles: vi.fn(),
  };
});

const useTelemetryEventsMock = vi.mocked(useTelemetryEvents);
const useTelemetryEventPayloadMock = vi.mocked(useTelemetryEventPayload);
const useTelemetrySessionTreeMock = vi.mocked(useTelemetrySessionTree);
const useTelemetrySessionFilesMock = vi.mocked(useTelemetrySessionFiles);

let mockPathname = "/transcripts/session-1";

const rootSession = {
  id: "session-1",
  user_id: "user-1",
  device_id: null,
  tool: "claude" as const,
  external_session_id: "ext-root",
  started_at: "2026-06-02T12:00:00Z",
  last_event_at: "2026-06-02T12:05:00Z",
  cwd: "/repo",
  repo_owner: "abhirupghosh",
  repo_name: "neura",
  branch: "main",
  base_commit: "abcdef1234567890",
  created_at: "2026-06-02T12:00:00Z",
  repo_full_name: "abhirupghosh/neura",
  repo_owner_canonical: "abhirupghosh",
  repo_matched: true,
  kind: "human_root" as const,
  nick: null,
  parent_external_id: null,
  first_prompt_preview: "Ship the transcript family view.",
};

const childSession = {
  ...rootSession,
  id: "child-1",
  external_session_id: "ext-child",
  kind: "spawned_subagent" as const,
  nick: "explore",
  parent_external_id: "ext-root",
  first_prompt_preview: "Read the parser.",
};

describe("sessionHref", () => {
  it("sends human roots to the family page and children to the agent page", () => {
    expect(sessionHref(rootSession)).toBe("/transcripts/session-1");
    expect(sessionHref(childSession)).toBe("/transcripts/agents/child-1");
    expect(isChildSession(childSession)).toBe(true);
    expect(
      sessionHref({
        id: "wf-1",
        kind: "workflow_run",
        parent_external_id: null,
      }),
    ).toBe("/transcripts/agents/wf-1");
  });
});

describe("SessionNetworkChrome", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    mockPathname = "/transcripts/session-1";
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    useTelemetryEventsMock.mockReturnValue({
      data: { events: [], next_after_seq: null },
      error: undefined,
      isLoading: false,
    } as ReturnType<typeof useTelemetryEvents>);
    useTelemetryEventPayloadMock.mockReturnValue({
      data: undefined,
      error: undefined,
      isLoading: false,
    } as ReturnType<typeof useTelemetryEventPayload>);
    useTelemetrySessionTreeMock.mockReturnValue({
      data: {
        session: rootSession,
        ancestors: [],
        children: [{ session: childSession, rel: "spawned_subagent" }],
      },
      error: undefined,
      isLoading: false,
    } as ReturnType<typeof useTelemetrySessionTree>);
    useTelemetrySessionFilesMock.mockReturnValue({
      data: {
        files: [
          {
            path_rel: "src/neura/main.py",
            access: "edit",
            n: 4,
            last_at: "2026-06-02T12:04:00Z",
            lines_added: 8,
            lines_removed: 1,
          },
        ],
      },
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

  it("renders family chrome, child chips, and file hotspots", async () => {
    await act(async () => {
      root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
    });

    expect(container.textContent).toContain("Session family");
    expect(container.textContent).toContain("Ship the transcript family view.");
    expect(container.textContent).toContain("subagent · explore");
    expect(container.textContent).toContain("neura/main.py");
    expect(container.textContent).toContain("edit 4");
  });

  it("expands one child level and links to the agent page", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: {
        events: [
          {
            id: "e1",
            session_id: "child-1",
            seq: 1,
            type: "user_message",
            payload: { _summary: true, text: "Read the parser." },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
    });

    const chip = [...container.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("explore"),
    );
    expect(chip).toBeTruthy();
    await act(async () => {
      chip?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(container.textContent).toContain("One level of this child");
    expect(container.textContent).toContain("Read the parser.");
    const agentLink = container.querySelector("a[href='/transcripts/agents/child-1']");
    expect(agentLink).toBeTruthy();
  });

  it("labels the agent page when opened from /transcripts/agents", async () => {
    mockPathname = "/transcripts/agents/child-1";
    useTelemetrySessionTreeMock.mockReturnValue({
      data: {
        session: childSession,
        ancestors: [{ session: rootSession }],
        children: [],
      },
      error: undefined,
      isLoading: false,
    } as ReturnType<typeof useTelemetrySessionTree>);

    await act(async () => {
      root.render(<SessionNetworkChrome session={childSession} sessionId="child-1" />);
    });

    expect(container.textContent).toContain("Agent");
    expect(container.textContent).toContain("human");
  });
});

describe("EventInspector", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    useTelemetryEventPayloadMock.mockReturnValue({
      data: {
        events: [
          {
            id: "event-1",
            session_id: "session-1",
            seq: 1,
            type: "tool_result",
            payload: { output: "full terminal dump" },
            payload_mode: "full",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          },
        ],
        next_after_seq: null,
      },
      error: undefined,
      isLoading: false,
    } as ReturnType<typeof useTelemetryEventPayload>);
  });

  afterEach(() => {
    act(() => {
      root.unmount();
    });
    container.remove();
  });

  it("loads the full payload in the sidebar", async () => {
    await act(async () => {
      root.render(
        <EventInspector
          event={{
            id: "event-1",
            session_id: "session-1",
            seq: 1,
            type: "tool_result",
            payload: { _summary: true, text: "truncated" },
            payload_mode: "summary",
            occurred_at: "2026-06-02T12:01:00Z",
            ingested_at: "2026-06-02T12:01:01Z",
          }}
          onClose={() => undefined}
        />,
      );
    });

    expect(container.querySelector("[data-testid='transcripts-event-inspector']")).toBeTruthy();
    expect(container.textContent).toContain("full terminal dump");
  });
});
