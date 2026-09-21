import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import {
  useTelemetryEvents,
  useTelemetryEventPayload,
  useTelemetrySessionFiles,
  useTelemetrySessionMemory,
  useTelemetrySessionTree,
} from "@/lib/api/telemetry";

import {
  EventInspector,
  ResumeCopyControl,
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
    useTelemetrySessionMemory: vi.fn(),
  };
});

const useTelemetryEventsMock = vi.mocked(useTelemetryEvents);
const useTelemetryEventPayloadMock = vi.mocked(useTelemetryEventPayload);
const useTelemetrySessionTreeMock = vi.mocked(useTelemetrySessionTree);
const useTelemetrySessionFilesMock = vi.mocked(useTelemetrySessionFiles);
const useTelemetrySessionMemoryMock = vi.mocked(useTelemetrySessionMemory);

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

const childSessionTwo = {
  ...rootSession,
  id: "child-2",
  external_session_id: "ext-child-2",
  kind: "workflow_agent" as const,
  nick: "implementer",
  parent_external_id: "ext-root",
  first_prompt_preview: "Write the parser.",
};

function childEvent(sessionId: string, text: string) {
  return {
    id: `${sessionId}-e1`,
    session_id: sessionId,
    seq: 1,
    type: "user_message",
    payload: { _summary: true, text },
    payload_mode: "summary" as const,
    occurred_at: "2026-06-02T12:01:00Z",
    ingested_at: "2026-06-02T12:01:01Z",
  };
}

/**
 * Find a retry affordance by testid, assert it is a real focusable `<button>`
 * (keyboard-reachable, not a click-only div), and click it.
 */
function clickRetry(container: HTMLElement, testId: string): void {
  const button = container.querySelector(`[data-testid='${testId}']`);
  expect(button).toBeTruthy();
  expect(button?.tagName).toBe("BUTTON");
  expect((button as HTMLButtonElement).disabled).toBe(false);
  act(() => {
    button?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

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
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);
    useTelemetryEventPayloadMock.mockReturnValue({
      data: undefined,
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEventPayload>);
    useTelemetrySessionTreeMock.mockReturnValue({
      data: {
        session: rootSession,
        ancestors: [],
        children: [{ session: childSession, rel: "spawned_subagent" }],
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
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
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetrySessionFiles>);
    useTelemetrySessionMemoryMock.mockReturnValue({
      data: { files: [] },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetrySessionMemory>);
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

  it("renders harness memory files on the agent path", async () => {
    useTelemetrySessionMemoryMock.mockReturnValue({
      data: {
        files: [
          {
            locator: "-home-a-data-code-neura/MEMORY.md",
            role: "index",
            on_path: "loaded",
            content: "# Memory Index\n- workbench split-brain",
          },
          {
            locator: "-home-a-data-code-neura/workbench-mcp-split-brain.md",
            role: "topic",
            on_path: "available",
            content: "tables in wrong DB",
          },
        ],
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetrySessionMemory>);

    await act(async () => {
      root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
    });

    expect(container.textContent).toContain("Memory · 2");
    expect(container.textContent).toContain("MEMORY.md");
    expect(container.textContent).toContain("loaded");
  });

  it("hides system-prompt previews and unix-epoch start times", async () => {
    const noisy = {
      ...rootSession,
      first_prompt_preview: "You are `/root`, the primary agent in a team",
      started_at: "1970-01-01T00:00:00Z",
    };
    useTelemetrySessionTreeMock.mockReturnValue({
      data: {
        session: noisy,
        ancestors: [],
        children: [],
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetrySessionTree>);

    await act(async () => {
      root.render(<SessionNetworkChrome session={noisy} sessionId="session-1" />);
    });

    expect(container.textContent).not.toContain("You are `/root`");
    expect(container.textContent).not.toContain("Started:");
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
      isValidating: false,
      mutate: vi.fn(),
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
    expect(useTelemetryEventsMock).toHaveBeenCalledWith("child-1", {
      limit: 8,
      payloadMode: "summary",
    });
  });

  it("collapses the expanded child when the session changes", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: { events: [], next_after_seq: null },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
    });
    const chip = [...container.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("explore"),
    );
    await act(async () => {
      chip?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(container.textContent).toContain("One level of this child");

    // Expansion is keyed by session id, so navigating to a sibling session
    // drops the preview without needing a reset effect.
    await act(async () => {
      root.render(<SessionNetworkChrome session={rootSession} sessionId="session-2" />);
    });
    expect(container.textContent).not.toContain("One level of this child");

    // Returning restores it. This is a deliberate difference from the
    // reset effect this replaced, which discarded the expansion on every
    // sessionId change: the app-router page is reconciled rather than
    // remounted on navigation, so keying by sessionId means each session
    // keeps its own expansion instead of all of them sharing one slot.
    // Nothing downstream can go stale — the chip only renders when the
    // id is still among the current session's children.
    await act(async () => {
      root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
    });
    expect(container.textContent).toContain("One level of this child");
  });

  it("shows a child-events error instead of an empty preview list", async () => {
    useTelemetryEventsMock.mockReturnValue({
      data: undefined,
      error: Object.assign(new Error("child events unavailable"), { status: 500 }),
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
    });

    const chip = [...container.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("explore"),
    );
    await act(async () => {
      chip?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(container.querySelector("[data-testid='session-child-events-error']")?.textContent).toContain(
      "child events unavailable",
    );
    expect(container.textContent).toContain("One level of this child");
    expect(container.textContent).not.toContain("Read the parser.");
  });

  it("reloads the preview when switching between children", async () => {
    useTelemetrySessionTreeMock.mockReturnValue({
      data: {
        session: rootSession,
        ancestors: [],
        children: [
          { session: childSession, rel: "spawned_subagent" },
          { session: childSessionTwo, rel: "workflow_agent" },
        ],
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetrySessionTree>);
    useTelemetryEventsMock.mockImplementation((sessionId?: string | null) => {
      if (sessionId === "child-1") {
        return {
          data: { events: [childEvent("child-1", "Read the parser.")], next_after_seq: null },
          error: undefined,
          isLoading: false,
          isValidating: false,
          mutate: vi.fn(),
        } as ReturnType<typeof useTelemetryEvents>;
      }
      if (sessionId === "child-2") {
        return {
          data: { events: [childEvent("child-2", "Write the parser.")], next_after_seq: null },
          error: undefined,
          isLoading: false,
          isValidating: false,
          mutate: vi.fn(),
        } as ReturnType<typeof useTelemetryEvents>;
      }
      return {
        data: { events: [], next_after_seq: null },
        error: undefined,
        isLoading: false,
        isValidating: false,
        mutate: vi.fn(),
      } as ReturnType<typeof useTelemetryEvents>;
    });

    await act(async () => {
      root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
    });

    const explore = [...container.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("explore"),
    );
    await act(async () => {
      explore?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(useTelemetryEventsMock).toHaveBeenCalledWith("child-1", {
      limit: 8,
      payloadMode: "summary",
    });
    expect(container.textContent).toContain("Read the parser.");
    expect(container.textContent).not.toContain("Write the parser.");

    const implementer = [...container.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("implementer"),
    );
    await act(async () => {
      implementer?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(useTelemetryEventsMock).toHaveBeenCalledWith("child-2", {
      limit: 8,
      payloadMode: "summary",
    });
    expect(container.textContent).toContain("Write the parser.");
    expect(container.textContent).not.toContain("Read the parser.");
    expect(container.querySelector("a[href='/transcripts/agents/child-2']")).toBeTruthy();
  });

  it("shows tree and files errors instead of empty family or chips", async () => {
    useTelemetrySessionTreeMock.mockReturnValue({
      data: undefined,
      error: Object.assign(new Error("tree unavailable"), { status: 500 }),
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetrySessionTree>);
    useTelemetrySessionFilesMock.mockReturnValue({
      data: undefined,
      error: Object.assign(new Error("files unavailable"), { status: 503 }),
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetrySessionFiles>);

    await act(async () => {
      root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
    });

    expect(container.querySelector("[data-testid='session-tree-error']")?.textContent).toContain(
      "tree unavailable",
    );
    expect(container.querySelector("[data-testid='session-files-error']")?.textContent).toContain(
      "files unavailable",
    );
    expect(container.textContent).not.toContain("Children · one nested level");
    expect(container.textContent).not.toContain("neura/main.py");
    expect(container.textContent).not.toContain("subagent · explore");
  });

  it("does not treat an empty files list as a fetch failure", async () => {
    useTelemetrySessionFilesMock.mockReturnValue({
      data: { files: [] },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetrySessionFiles>);

    await act(async () => {
      root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
    });

    expect(container.querySelector("[data-testid='session-files-error']")).toBeNull();
    expect(container.textContent).not.toContain("neura/main.py");
    expect(container.textContent).toContain("subagent · explore");
  });

  it("closes the child preview when the session id changes", async () => {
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
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
    });

    const chip = [...container.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("explore"),
    );
    await act(async () => {
      chip?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(container.textContent).toContain("One level of this child");
    expect(useTelemetryEventsMock).toHaveBeenCalledWith("child-1", {
      limit: 8,
      payloadMode: "summary",
    });

    useTelemetryEventsMock.mockClear();
    useTelemetrySessionTreeMock.mockReturnValue({
      data: {
        session: { ...rootSession, id: "session-2" },
        ancestors: [],
        children: [],
      },
      error: undefined,
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetrySessionTree>);

    await act(async () => {
      root.render(
        <SessionNetworkChrome
          session={{ ...rootSession, id: "session-2" }}
          sessionId="session-2"
        />,
      );
    });

    expect(container.textContent).not.toContain("One level of this child");
    expect(container.textContent).not.toContain("Read the parser.");
    expect(useTelemetryEventsMock).not.toHaveBeenCalled();
  });

  it("does not throw when a tree error lands after a child was expanded", async () => {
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
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEvents>);

    await act(async () => {
      root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
    });

    const chip = [...container.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("explore"),
    );
    await act(async () => {
      chip?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(container.textContent).toContain("One level of this child");

    useTelemetryEventsMock.mockClear();
    useTelemetrySessionTreeMock.mockReturnValue({
      data: undefined,
      error: Object.assign(new Error("tree unavailable"), { status: 500 }),
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetrySessionTree>);

    await act(async () => {
      root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
    });

    expect(container.querySelector("[data-testid='session-tree-error']")).toBeTruthy();
    expect(container.textContent).not.toContain("One level of this child");
    expect(useTelemetryEventsMock).not.toHaveBeenCalled();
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
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetrySessionTree>);

    await act(async () => {
      root.render(<SessionNetworkChrome session={childSession} sessionId="child-1" />);
    });

    expect(container.textContent).toContain("Agent");
    expect(container.textContent).toContain("human");
  });

  // Every per-section error is backed by its own SWR hook, so recovery must be
  // per-section too: the Retry re-runs that hook's `mutate` and nothing else.
  describe("per-section retry", () => {
    it("retries only the session tree from the tree error", async () => {
      const retryTree = vi.fn();
      useTelemetrySessionTreeMock.mockReturnValue({
        data: undefined,
        error: Object.assign(new Error("tree unavailable"), { status: 500 }),
        isLoading: false,
        isValidating: false,
        mutate: retryTree,
      } as unknown as ReturnType<typeof useTelemetrySessionTree>);

      await act(async () => {
        root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
      });

      clickRetry(container, "session-tree-error-retry");
      expect(retryTree).toHaveBeenCalledTimes(1);
      // The error text itself is untouched by the added affordance.
      expect(container.querySelector("[data-testid='session-tree-error']")?.textContent).toContain(
        "tree unavailable",
      );
    });

    it("retries only the file hotspots from the files error", async () => {
      const retryFiles = vi.fn();
      useTelemetrySessionFilesMock.mockReturnValue({
        data: undefined,
        error: Object.assign(new Error("files unavailable"), { status: 503 }),
        isLoading: false,
        isValidating: false,
        mutate: retryFiles,
      } as unknown as ReturnType<typeof useTelemetrySessionFiles>);

      await act(async () => {
        root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
      });

      clickRetry(container, "session-files-error-retry");
      expect(retryFiles).toHaveBeenCalledTimes(1);
    });

    it("retries only the memory files from the memory error", async () => {
      const retryMemory = vi.fn();
      useTelemetrySessionMemoryMock.mockReturnValue({
        data: undefined,
        error: Object.assign(new Error("memory unavailable"), { status: 500 }),
        isLoading: false,
        isValidating: false,
        mutate: retryMemory,
      } as unknown as ReturnType<typeof useTelemetrySessionMemory>);

      await act(async () => {
        root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
      });

      clickRetry(container, "session-memory-error-retry");
      expect(retryMemory).toHaveBeenCalledTimes(1);
      expect(
        container.querySelector("[data-testid='session-memory-error']")?.textContent,
      ).toContain("memory unavailable");
    });

    it("retries only the child events from the child-preview error", async () => {
      const retryEvents = vi.fn();
      useTelemetryEventsMock.mockReturnValue({
        data: undefined,
        error: Object.assign(new Error("child events unavailable"), { status: 500 }),
        isLoading: false,
        isValidating: false,
        mutate: retryEvents,
      } as unknown as ReturnType<typeof useTelemetryEvents>);

      await act(async () => {
        root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
      });

      const chip = [...container.querySelectorAll("button")].find((button) =>
        button.textContent?.includes("explore"),
      );
      await act(async () => {
        chip?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      });

      clickRetry(container, "session-child-events-error-retry");
      expect(retryEvents).toHaveBeenCalledTimes(1);
    });

    it("keeps loading and empty states free of retry chrome", async () => {
      useTelemetrySessionTreeMock.mockReturnValue({
        data: undefined,
        error: undefined,
        isLoading: true,
        isValidating: true,
        mutate: vi.fn(),
      } as unknown as ReturnType<typeof useTelemetrySessionTree>);
      useTelemetrySessionFilesMock.mockReturnValue({
        data: { files: [] },
        error: undefined,
        isLoading: false,
        isValidating: false,
        mutate: vi.fn(),
      } as unknown as ReturnType<typeof useTelemetrySessionFiles>);

      await act(async () => {
        root.render(<SessionNetworkChrome session={rootSession} sessionId="session-1" />);
      });

      expect(container.querySelector("[data-testid='session-tree-loading']")).toBeTruthy();
      expect(container.querySelector("[data-testid='session-tree-error-retry']")).toBeNull();
      expect(container.querySelector("[data-testid='session-files-error-retry']")).toBeNull();
    });
  });
});

describe("ResumeCopyControl", () => {
  let container: HTMLDivElement;
  let root: Root;

  const resume = {
    available: true,
    reason: null,
    tool: "grok",
    resume_id: "01a00854-96cc-7481-91a3-4ba2e03ae6fa",
    hostname: "dev-linux-1",
    tailnet: "dev-linux-1",
    command: "grok --resume 01a00854-96cc-7481-91a3-4ba2e03ae6fa",
    sources: [
      {
        tailnet: "dev-linux-1",
        is_session_host: true,
        command: "ssh dev-linux-1 -t 'grok --resume 01a00854-96cc-7481-91a3-4ba2e03ae6fa'",
      },
      {
        tailnet: "devbox",
        is_session_host: false,
        command: "ssh devbox -t 'grok --resume 01a00854-96cc-7481-91a3-4ba2e03ae6fa'",
      },
    ],
  };

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: vi.fn().mockResolvedValue(undefined) },
    });
  });

  afterEach(() => {
    act(() => {
      root.unmount();
    });
    container.remove();
  });

  it("defaults to the on-host command and can switch to a tailnet SSH copy", async () => {
    await act(async () => {
      root.render(<ResumeCopyControl resume={resume} />);
    });

    expect(container.querySelector("[data-testid='resume-command']")?.textContent).toBe(
      "grok --resume 01a00854-96cc-7481-91a3-4ba2e03ae6fa",
    );

    const select = container.querySelector("select") as HTMLSelectElement;
    expect(select.value).toBe("local");
    await act(async () => {
      select.value = "devbox";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(container.querySelector("[data-testid='resume-command']")?.textContent).toBe(
      "ssh devbox -t 'grok --resume 01a00854-96cc-7481-91a3-4ba2e03ae6fa'",
    );

    const copy = [...container.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("Copy"),
    );
    await act(async () => {
      copy?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      "ssh devbox -t 'grok --resume 01a00854-96cc-7481-91a3-4ba2e03ae6fa'",
    );
  });

  it("explains when a session cannot be resumed", async () => {
    await act(async () => {
      root.render(
        <ResumeCopyControl
          resume={{
            ...resume,
            available: false,
            command: null,
            reason: "grok id is not a session UUID (old daemon used the cwd path)",
            sources: [],
          }}
        />,
      );
    });
    expect(container.querySelector("[data-testid='resume-copy-unavailable']")?.textContent).toContain(
      "old daemon",
    );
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
      isValidating: false,
      mutate: vi.fn(),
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

  it("shows a payload error instead of the summary as the full event", async () => {
    useTelemetryEventPayloadMock.mockReturnValue({
      data: undefined,
      error: Object.assign(new Error("payload unavailable"), { status: 502 }),
      isLoading: false,
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEventPayload>);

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

    expect(container.querySelector("[data-testid='event-payload-error']")?.textContent).toContain(
      "payload unavailable",
    );
    expect(container.textContent).not.toContain("truncated");
  });

  it("rejects a next-row after_seq payload that does not match the selected event", async () => {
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
      isValidating: false,
      mutate: vi.fn(),
    } as ReturnType<typeof useTelemetryEventPayload>);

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

    expect(container.querySelector("[data-testid='event-payload-mismatch']")?.textContent).toContain(
      "did not match this event",
    );
    expect(container.textContent).not.toContain("next row after seq-1");
    expect(container.textContent).not.toContain("truncated");
  });

  const selectedEvent = {
    id: "event-1",
    session_id: "session-1",
    seq: 1,
    type: "tool_result",
    payload: { _summary: true, text: "truncated" },
    payload_mode: "summary" as const,
    occurred_at: "2026-06-02T12:01:00Z",
    ingested_at: "2026-06-02T12:01:01Z",
  };

  it("retries the payload fetch from the payload error", async () => {
    const retryPayload = vi.fn();
    useTelemetryEventPayloadMock.mockReturnValue({
      data: undefined,
      error: Object.assign(new Error("payload unavailable"), { status: 502 }),
      isLoading: false,
      isValidating: false,
      mutate: retryPayload,
    } as unknown as ReturnType<typeof useTelemetryEventPayload>);

    await act(async () => {
      root.render(<EventInspector event={selectedEvent} onClose={() => undefined} />);
    });

    clickRetry(container, "event-payload-error-retry");
    expect(retryPayload).toHaveBeenCalledTimes(1);
  });

  it("retries the payload fetch from a next-row mismatch", async () => {
    // The mismatch is not a hard failure — `after_seq = seq - 1` can land on
    // the next row when a page boundary shifts — so a re-fetch can fix it.
    const retryPayload = vi.fn();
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
      isValidating: false,
      mutate: retryPayload,
    } as unknown as ReturnType<typeof useTelemetryEventPayload>);

    await act(async () => {
      root.render(<EventInspector event={selectedEvent} onClose={() => undefined} />);
    });

    clickRetry(container, "event-payload-mismatch-retry");
    expect(retryPayload).toHaveBeenCalledTimes(1);
  });

  it("leaves the happy-path payload view free of retry chrome", async () => {
    await act(async () => {
      root.render(<EventInspector event={selectedEvent} onClose={() => undefined} />);
    });

    expect(container.querySelector("[data-testid='event-payload-error-retry']")).toBeNull();
    expect(container.querySelector("[data-testid='event-payload-mismatch-retry']")).toBeNull();
  });
});
