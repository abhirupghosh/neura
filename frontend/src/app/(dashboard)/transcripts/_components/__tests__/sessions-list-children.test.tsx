/**
 * Agent runs are not rows of the transcripts list, nor disclosed inside it.
 *
 * Founder requirement: runs another agent launched (subagents, workflow runs
 * and their agents) are not visible on the transcripts pages, only on the
 * parent agent's page. So the list asks the backend for family roots only,
 * never fetches a family's children, and turns a root's child count into a
 * link to the parent's page opened on its child list. The one exception is
 * the "No captured parent" view (`orphans`): agent runs whose launcher was
 * never uploaded have no parent page, so they are listed there, marked.
 *
 * Scaffold (SWR + `createRoot`/`act` mounting) is the one from
 * `sessions-list-repo-label.test.tsx`.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  SessionListResponse,
  TelemetrySession,
  TelemetryApiError,
  UseTelemetrySessionsOptions,
} from "@/lib/api/telemetry";

// ---------- Mocks ----------

let mockSessionsResult: {
  data?: SessionListResponse;
  error?: TelemetryApiError;
  isLoading: boolean;
  mutate?: () => void;
};
const sessionsCalls: UseTelemetrySessionsOptions[] = [];
const treeCalls: string[] = [];

vi.mock("@/lib/api/telemetry", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/telemetry")>();
  return {
    ...actual,
    useTelemetrySessions: (opts: UseTelemetrySessionsOptions) => {
      sessionsCalls.push(opts);
      return mockSessionsResult;
    },
    // Recorded so a case can prove the list never fetches a family.
    useTelemetrySessionTree: (id: string) => {
      treeCalls.push(id);
      return { data: undefined, error: undefined, isLoading: false, mutate: vi.fn() };
    },
  };
});

vi.mock("next/link", () => ({
  default: ({
    children,
    ...rest
  }: { children: React.ReactNode } & Record<string, unknown>) => (
    <a {...(rest as Record<string, string>)}>{children}</a>
  ),
}));

vi.mock("@/components/ui/scroll-area", () => ({
  ScrollArea: ({ children, className }: { children: React.ReactNode; className?: string }) => (
    <div className={className}>{children}</div>
  ),
}));

import { SessionsList } from "../sessions-list";

// ---------- Helpers ----------

function makeSession(overrides: Partial<TelemetrySession>): TelemetrySession {
  return {
    id: "sess-1",
    user_id: "user-1",
    device_id: null,
    tool: "claude",
    external_session_id: "abcdef0123456789",
    started_at: null,
    last_event_at: null,
    cwd: null,
    repo_owner: null,
    repo_name: null,
    branch: null,
    base_commit: null,
    created_at: "2026-01-01T00:00:00Z",
    repo_full_name: null,
    repo_owner_canonical: null,
    repo_matched: false,
    ...overrides,
  };
}

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

function rows(): HTMLElement[] {
  return Array.from(
    container.querySelectorAll<HTMLElement>("[data-testid='transcripts-session-row']"),
  );
}

beforeEach(() => {
  mockSessionsResult = {
    data: undefined,
    error: undefined,
    isLoading: false,
    mutate: vi.fn(),
  };
  sessionsCalls.length = 0;
  treeCalls.length = 0;
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
});

describe("SessionsList: agent runs live on their parent's page", () => {
  it("asks for family roots only, never the flat list", async () => {
    mockSessionsResult = { data: { sessions: [], next_cursor: null }, isLoading: false };
    await mount(<SessionsList />);

    expect(sessionsCalls.at(-1)?.rollUpChildren).toBe(true);
    expect(sessionsCalls.at(-1)?.orphans).toBe(false);
  });

  it("links a root's child count to its page, opened on the child list", async () => {
    mockSessionsResult = {
      data: {
        sessions: [makeSession({ id: "root-1", child_count: 15, kind: "human_root" })],
        next_cursor: null,
      },
      isLoading: false,
    };
    await mount(<SessionsList />);

    // One row: the family is the root, its fifteen runs are not rows.
    expect(rows()).toHaveLength(1);
    const link = container.querySelector<HTMLAnchorElement>(
      "[data-testid='session-row-children-link']",
    );
    expect(link?.getAttribute("href")).toBe("/transcripts/root-1?children=open");
    expect(link?.textContent).toContain("15 subagent runs");
    // Not a disclosure: nothing to expand, nothing fetched.
    expect(container.querySelector("[data-testid='session-row-children-toggle']")).toBeNull();
    expect(treeCalls).toEqual([]);
  });

  it("uses the singular for one run", async () => {
    mockSessionsResult = {
      data: { sessions: [makeSession({ id: "root-1", child_count: 1 })], next_cursor: null },
      isLoading: false,
    };
    await mount(<SessionsList />);

    expect(
      container.querySelector("[data-testid='session-row-children-link']")?.textContent,
    ).toContain("1 subagent run");
    expect(
      container.querySelector("[data-testid='session-row-children-link']")?.textContent,
    ).not.toContain("runs");
  });

  it("shows no link for a session that launched nothing", async () => {
    mockSessionsResult = {
      data: { sessions: [makeSession({ id: "root-1", child_count: 0 })], next_cursor: null },
      isLoading: false,
    };
    await mount(<SessionsList />);

    expect(container.querySelector("[data-testid='session-row-children-link']")).toBeNull();
  });
});

describe("SessionsList: the No captured parent view", () => {
  it("asks for the orphans and marks why each one is here", async () => {
    mockSessionsResult = {
      data: {
        sessions: [
          makeSession({
            id: "lost-1",
            kind: "spawned_subagent",
            parent_external_id: "never-uploaded",
            orphan_reason: "parent_not_captured",
          }),
          makeSession({
            id: "exec-1",
            tool: "codex",
            external_session_id: "exec-external-id",
            orphan_reason: "automated",
          }),
        ],
        next_cursor: null,
      },
      isLoading: false,
    };
    await mount(<SessionsList orphans />);

    expect(sessionsCalls.at(-1)?.rollUpChildren).toBe(true);
    expect(sessionsCalls.at(-1)?.orphans).toBe(true);
    const marks = Array.from(
      container.querySelectorAll<HTMLElement>("[data-testid='session-row-orphan']"),
    );
    expect(marks.map((mark) => mark.textContent)).toEqual([
      "parent not captured",
      "automated",
    ]);
    expect(marks.map((mark) => mark.dataset.orphanReason)).toEqual([
      "parent_not_captured",
      "automated",
    ]);
    // An agent run still opens on its own (agent) page.
    const links = Array.from(
      container.querySelectorAll<HTMLAnchorElement>("[data-testid='transcripts-session-link']"),
    ).map((a) => a.getAttribute("href"));
    expect(links).toEqual(["/transcripts/agents/lost-1", "/transcripts/exec-1"]);
    // The old "child of …" caption is gone with the flat view it served.
    expect(container.querySelector("[data-testid='session-parent-chip']")).toBeNull();
  });
});
