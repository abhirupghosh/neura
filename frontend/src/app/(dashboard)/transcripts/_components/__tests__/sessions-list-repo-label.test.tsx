/**
 * Repo-label rendering tests, driven through the exported `SessionsList`.
 *
 * The label itself now comes from `sessionRepoLabel` (unit-tested in
 * `session-title.test.ts`); these cases keep asserting that the *list* wires
 * it up — a real mount, real row markup, one mocked session per case.
 *
 * Covers the source-precedence ladder:
 *   1. canonical repo_full_name when repo_matched
 *   2. cwd-derived repo_owner/repo_name
 *   3. the cwd's basename, as "Not linked · <basename>" — never the raw
 *      absolute path, which is machine-local noise for every other reader
 *   4. "No repo context" when everything is null
 * plus the `#branch` worktree suffix appended across all repo-name sources.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type {
  SessionListResponse,
  TelemetrySession,
  TelemetryApiError,
} from "@/lib/api/telemetry";

// ---------- Mocks ----------

let mockSessionsResult: {
  data?: SessionListResponse;
  error?: TelemetryApiError;
  isLoading: boolean;
  /** SWR's revalidate handle — the list Retry button calls this. */
  mutate?: () => void;
};

/** Only mounted once a row's subagent disclosure is expanded. */
let mockTreeResult: {
  data?: { children: Array<{ session: TelemetrySession }> };
  error?: TelemetryApiError;
  isLoading: boolean;
  mutate?: () => void;
};

vi.mock("@/lib/api/telemetry", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/telemetry")>();
  return {
    ...actual,
    useTelemetrySessions: () => mockSessionsResult,
    useTelemetrySessionTree: () => mockTreeResult,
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

beforeEach(() => {
  mockSessionsResult = {
    data: undefined,
    error: undefined,
    isLoading: false,
    mutate: vi.fn(),
  };
  mockTreeResult = {
    data: undefined,
    error: undefined,
    isLoading: false,
    mutate: vi.fn(),
  };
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

/** Mount one session and return its rendered repo-label text. */
async function repoLabelFor(
  overrides: Partial<TelemetrySession>,
): Promise<string> {
  mockSessionsResult = {
    data: { sessions: [makeSession(overrides)], next_cursor: null },
    error: undefined,
    isLoading: false,
  };
  await mount(<SessionsList />);
  const row = container.querySelector(
    "[data-testid='transcripts-session-row']",
  );
  if (!row) throw new Error("session row did not render");
  return row.querySelector("[data-testid='session-row-repo']")?.textContent ?? "";
}

// ---------- Tests ----------

describe("sessionRepoLabel (via SessionsList row)", () => {
  it("prefers canonical repo_full_name when repo_matched", async () => {
    // repo_full_name wins even when the cwd-derived owner/name are present
    // and different — proving precedence, not just non-null fallthrough.
    const label = await repoLabelFor({
      repo_matched: true,
      repo_full_name: "abhirupghosh/neura",
      repo_owner: "legacy-owner",
      repo_name: "legacy-name",
    });
    expect(label).toBe("abhirupghosh/neura");
  });

  it("ignores repo_full_name when repo_matched is false", async () => {
    // A full name present but not matched must not be trusted; fall to the
    // cwd-derived owner/name.
    const label = await repoLabelFor({
      repo_matched: false,
      repo_full_name: "abhirupghosh/neura",
      repo_owner: "acme",
      repo_name: "widget",
    });
    expect(label).toBe("acme/widget");
  });

  it("falls back to cwd-derived repo_owner/repo_name", async () => {
    const label = await repoLabelFor({
      repo_matched: false,
      repo_full_name: null,
      repo_owner: "acme",
      repo_name: "widget",
    });
    expect(label).toBe("acme/widget");
  });

  it("shows the cwd basename, not the absolute path, when no repo is derivable", async () => {
    const label = await repoLabelFor({
      repo_owner: null,
      repo_name: null,
      cwd: "/home/dev/scratch",
    });
    expect(label).toBe("Not linked · scratch");
    expect(label).not.toContain("/home/dev");
  });

  it("keeps an over-long cwd short by construction", async () => {
    // The old behaviour was an ellipsised 50-char tail of the path; the
    // basename is both shorter and actually meaningful.
    const longCwd = "/home/dev/" + "a".repeat(80);
    const label = await repoLabelFor({
      repo_owner: null,
      repo_name: null,
      cwd: longCwd,
    });
    expect(label).toBe("Not linked · " + "a".repeat(80));
    expect(label).not.toContain("/");
  });

  it("renders a placeholder when every repo source is null", async () => {
    const label = await repoLabelFor({
      repo_matched: false,
      repo_full_name: null,
      repo_owner: null,
      repo_name: null,
      cwd: null,
    });
    expect(label).toBe("No repo context");
  });

  it("appends #branch to the canonical full name", async () => {
    const label = await repoLabelFor({
      repo_matched: true,
      repo_full_name: "abhirupghosh/neura",
      branch: "feat/transcripts-repo-tying",
    });
    expect(label).toBe("abhirupghosh/neura#feat/transcripts-repo-tying");
  });

  it("appends #branch to the cwd-derived owner/name", async () => {
    const label = await repoLabelFor({
      repo_matched: false,
      repo_owner: "acme",
      repo_name: "widget",
      branch: "main",
    });
    expect(label).toBe("acme/widget#main");
  });

  it("does NOT append #branch to a raw-cwd fallback", async () => {
    // The branch suffix is only joined onto a repo-name base, never the
    // raw-cwd path branch — guards against the suffix leaking onto cwds.
    const label = await repoLabelFor({
      repo_owner: null,
      repo_name: null,
      cwd: "/home/dev/scratch",
      branch: "main",
    });
    expect(label).toBe("Not linked · scratch");
  });

  it("exposes a Grok filter pill", async () => {
    mockSessionsResult = {
      data: { sessions: [makeSession({})], next_cursor: null },
      error: undefined,
      isLoading: false,
    };
    await mount(<SessionsList />);
    expect(
      container.querySelector("[data-testid='transcripts-filter-grok']"),
    ).toBeTruthy();
  });

  it("links child sessions to the agent page and shows kind plus prompt", async () => {
    mockSessionsResult = {
      data: {
        sessions: [
          makeSession({
            id: "child-1",
            kind: "spawned_subagent",
            nick: "explore",
            parent_external_id: "ext-root",
            first_prompt_preview: "Read the parser.",
          }),
        ],
        next_cursor: null,
      },
      error: undefined,
      isLoading: false,
    };
    await mount(<SessionsList />);
    const link = container.querySelector(
      "[data-testid='transcripts-session-link']",
    );
    expect(link?.getAttribute("href")).toBe("/transcripts/agents/child-1");
    // The kind token prints the nick when there is one — it is what tells two
    // sibling subagents apart, where the literal word "subagent" is already
    // said by the indent.
    expect(
      container.querySelector("[data-testid='session-row-kind']")?.textContent,
    ).toContain("explore");
    expect(container.textContent).toContain("explore");
    expect(container.textContent).toContain("Read the parser.");
  });
});

describe("SessionsList error state", () => {
  it("offers a Retry that re-runs only the list fetch", async () => {
    const mutate = vi.fn();
    mockSessionsResult = {
      data: undefined,
      error: Object.assign(new Error("sessions unavailable"), {
        status: 503,
      }) as TelemetryApiError,
      isLoading: false,
      mutate,
    };
    await mount(<SessionsList />);

    expect(container.textContent).toContain("Failed to load transcripts");
    expect(container.textContent).toContain("sessions unavailable");

    const retry = container.querySelector(
      "[data-testid='transcripts-sessions-error-retry']",
    );
    expect(retry).toBeTruthy();
    // A real <button>, so it is reachable by keyboard, not just by pointer.
    expect(retry?.tagName).toBe("BUTTON");
    await act(async () => {
      retry?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(mutate).toHaveBeenCalledTimes(1);
  });

  it("does not render retry chrome on the loading or empty states", async () => {
    mockSessionsResult = {
      data: undefined,
      error: undefined,
      isLoading: true,
      mutate: vi.fn(),
    };
    await mount(<SessionsList />);
    expect(
      container.querySelector("[data-testid='transcripts-sessions-error-retry']"),
    ).toBeNull();

    mockSessionsResult = {
      data: { sessions: [], next_cursor: null },
      error: undefined,
      isLoading: false,
      mutate: vi.fn(),
    };
    await mount(<SessionsList />);
    expect(container.textContent).toContain("No transcripts yet");
    expect(
      container.querySelector("[data-testid='transcripts-sessions-error-retry']"),
    ).toBeNull();
  });
});

describe("SessionsList subagent disclosure", () => {
  /** A parent row carrying two subagent runs, collapsed on first render. */
  async function mountParent() {
    mockSessionsResult = {
      data: {
        sessions: [
          makeSession({
            id: "parent-1",
            child_count: 2,
            first_prompt_preview: "Ship the IA rework",
          }),
        ],
        next_cursor: null,
      },
      error: undefined,
      isLoading: false,
    };
    await mount(<SessionsList />);
    return container.querySelector("[data-testid='session-row-children-toggle']");
  }

  it("fetches children only once expanded, and indents them", async () => {
    mockTreeResult = {
      data: {
        children: [
          { session: makeSession({ id: "child-1", kind: "spawned_subagent" }) },
        ],
      },
      error: undefined,
      isLoading: false,
      mutate: vi.fn(),
    };
    const toggle = await mountParent();
    expect(toggle?.textContent).toContain("2 subagent runs");
    // Collapsed: no child row has been rendered yet.
    expect(
      container.querySelectorAll("[data-testid='transcripts-session-row']").length,
    ).toBe(1);

    await act(async () => {
      toggle?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    const rows = Array.from(
      container.querySelectorAll<HTMLElement>("[data-testid='transcripts-session-row']"),
    );
    expect(rows.length).toBe(2);
    expect(rows[1].dataset.depth).toBe("1");
    // A child is indented by the shared left rule it hangs off, not by an
    // inline margin — the rule is what makes the family read as one block.
    expect(rows[1].className).toContain("ml-6");
    expect(rows[1].className).toContain("border-l-2");
    expect(
      rows[1].querySelector("[data-testid='transcripts-session-link']")?.getAttribute("href"),
    ).toBe("/transcripts/agents/child-1");
  });

  it("offers an inline Retry when the child fetch fails", async () => {
    const mutate = vi.fn();
    mockTreeResult = {
      data: undefined,
      error: Object.assign(new Error("tree unavailable"), {
        status: 503,
      }) as TelemetryApiError,
      isLoading: false,
      mutate,
    };
    const toggle = await mountParent();
    await act(async () => {
      toggle?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(container.textContent).toContain("tree unavailable");
    const retry = container.querySelector(
      "[data-testid='session-children-error-retry']",
    );
    expect(retry?.tagName).toBe("BUTTON");
    await act(async () => {
      retry?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    expect(mutate).toHaveBeenCalledTimes(1);
  });
});
