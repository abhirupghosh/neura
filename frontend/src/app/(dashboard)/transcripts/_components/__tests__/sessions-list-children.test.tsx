/**
 * Inline subagent disclosure: the family cap.
 *
 * A family is a peek at what a session spawned, not a second list — an
 * unbounded 15-child family pushed the rest of Today, and every later date
 * header, below the fold at 1280x800. These cases pin the cap at
 * `INLINE_CHILD_CAP` (5) plus a one-way "Show N more" row, and that every
 * child row is handed its parent so the row can de-duplicate shared chrome.
 *
 * Scaffold (SWR + `createRoot`/`act` mounting) is the one from
 * `sessions-list-repo-label.test.tsx`; the disclosure cases there cover a
 * 2-child family, i.e. the under-cap path.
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

/**
 * Mount one parent carrying `count` subagent runs and expand its disclosure.
 * Returns nothing — the assertions read `container` directly.
 *
 * `childOverrides` lets a case vary one child away from its parent (a Codex
 * lane under a Claude root, say) without a second scaffold.
 */
async function mountExpandedFamily(
  count: number,
  childOverrides: (index: number) => Partial<TelemetrySession> = () => ({}),
): Promise<void> {
  mockSessionsResult = {
    data: {
      sessions: [
        makeSession({
          id: "parent-1",
          child_count: count,
          first_prompt_preview: "Ship the IA rework",
        }),
      ],
      next_cursor: null,
    },
    error: undefined,
    isLoading: false,
  };
  mockTreeResult = {
    data: {
      children: Array.from({ length: count }, (_, i) => ({
        session: makeSession({
          id: `child-${i + 1}`,
          external_session_id: `child-ext-${i + 1}`,
          kind: "spawned_subagent",
          ...childOverrides(i),
        }),
      })),
    },
    error: undefined,
    isLoading: false,
    mutate: vi.fn(),
  };
  await mount(<SessionsList />);
  const toggle = container.querySelector(
    "[data-testid='session-row-children-toggle']",
  );
  if (!toggle) throw new Error("children toggle did not render");
  await act(async () => {
    toggle.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

function childRows(): HTMLElement[] {
  return Array.from(
    container.querySelectorAll<HTMLElement>("[data-testid='transcripts-session-row']"),
  ).filter((row) => row.dataset.depth === "1");
}

function showMore(): HTMLElement | null {
  return container.querySelector<HTMLElement>(
    "[data-testid='session-children-show-more']",
  );
}

// ---------- Tests ----------

describe("SessionsList — inline subagent cap", () => {
  it("caps a 15-child family at 5 rows plus a Show-more control", async () => {
    await mountExpandedFamily(15);

    expect(childRows()).toHaveLength(5);
    const more = showMore();
    expect(more?.tagName).toBe("BUTTON");
    expect(more?.textContent).toContain("Show 10 more subagent runs");
  });

  it("reveals the rest and drops the control when Show-more is clicked", async () => {
    await mountExpandedFamily(15);

    await act(async () => {
      showMore()?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(childRows()).toHaveLength(15);
    expect(showMore()).toBeNull();
  });

  it("renders no control for a family of exactly the cap", async () => {
    await mountExpandedFamily(5);

    expect(childRows()).toHaveLength(5);
    expect(showMore()).toBeNull();
  });

  it("uses the singular form when exactly one run is hidden", async () => {
    await mountExpandedFamily(6);

    expect(childRows()).toHaveLength(5);
    expect(showMore()?.textContent).toContain("Show 1 more subagent run");
    expect(showMore()?.textContent).not.toContain("subagent runs");
  });

  it("still shows the retryable error instead of a capped list when the fetch fails", async () => {
    const mutate = vi.fn();
    mockSessionsResult = {
      data: {
        sessions: [makeSession({ id: "parent-1", child_count: 15 })],
        next_cursor: null,
      },
      error: undefined,
      isLoading: false,
    };
    mockTreeResult = {
      data: undefined,
      error: Object.assign(new Error("tree unavailable"), {
        status: 503,
      }) as TelemetryApiError,
      isLoading: false,
      mutate,
    };
    await mount(<SessionsList />);
    await act(async () => {
      container
        .querySelector("[data-testid='session-row-children-toggle']")
        ?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(container.textContent).toContain("tree unavailable");
    expect(showMore()).toBeNull();
    expect(childRows()).toHaveLength(0);
    expect(
      container.querySelector("[data-testid='session-children-error-retry']"),
    ).toBeTruthy();
  });

  /**
   * `parent` is optional on `SessionRowProps`, so dropping `parent={parent}`
   * from `sessions-list.tsx` typechecks cleanly and every row still renders —
   * it just silently restores a duplicated tool badge and `owner/repo#branch`
   * on all fifteen children, which is exactly the de-duplication the P0 asked
   * for. Nothing else in the suite touches the wiring: the repo-label file
   * asserts row counts, `data-depth` and the indent classes, and
   * `session-row.test.tsx` passes `parent` in directly. So these two cases
   * are the only thing standing between that prop and a silent regression,
   * and they assert the *effect*, not the prop.
   */
  describe("parent threading", () => {
    it("lets every visible child drop the chrome it inherited", async () => {
      await mountExpandedFamily(15);

      const rows = childRows();
      expect(rows).toHaveLength(5);
      // Same tool and same (null) repo context as the parent → neither is
      // restated on a child.
      for (const row of rows) {
        expect(row.querySelector("[data-testid='session-row-repo']")).toBeNull();
        expect(row.textContent).not.toContain("claude");
      }
      // The parent still says both, once.
      const parentRow = container.querySelector<HTMLElement>(
        "[data-testid='transcripts-session-row'][data-depth='0']",
      );
      expect(parentRow?.textContent).toContain("claude");
    });

    it("keeps the badge on a child that did not inherit the tool", async () => {
      // A Claude root routinely hands one lane to Codex. That child is not
      // restating the parent, so its badge survives — which is what proves
      // the first case is de-duplication and not a blanket suppression.
      await mountExpandedFamily(15, (index) =>
        index === 1 ? { tool: "codex" } : {},
      );

      const rows = childRows();
      const withBadge = rows.filter((row) => row.textContent?.includes("codex"));
      expect(withBadge).toHaveLength(1);
      expect(
        rows.filter((row) => row.textContent?.includes("claude")),
      ).toHaveLength(0);
    });
  });
});

describe("SessionsList — the 'child of …' chip", () => {
  /**
   * The chip is a caption *for* the card below it, not a member of a family.
   * It shares a wrapper with the row, and when that wrapper collapsed to
   * `space-y-0` (which the family needs — the left rule is what makes a family
   * read as one block) the chip lost its last separation and sat flush on the
   * card's 1px border, reading as clipped text. The family's zero gap and the
   * chip's own gap are two different decisions and now live on two wrappers.
   */
  it("keeps air between the chip and the card it labels", async () => {
    mockSessionsResult = {
      data: {
        sessions: [
          makeSession({
            id: "child-row",
            parent_external_id: "abc12345def",
            kind: "spawned_subagent",
          }),
        ],
        next_cursor: null,
      },
      error: undefined,
      isLoading: false,
    };
    await mount(<SessionsList showSubagentRuns />);

    const chip = container.querySelector<HTMLElement>(
      "[data-testid='session-parent-chip']",
    );
    expect(chip?.textContent).toContain("child of abc12345");
    expect(chip?.classList.contains("mb-1")).toBe(true);
    // …and the chip is not inside the wrapper that zeroes the family's gaps.
    expect(chip?.parentElement?.classList.contains("space-y-0")).toBe(false);
  });
});
