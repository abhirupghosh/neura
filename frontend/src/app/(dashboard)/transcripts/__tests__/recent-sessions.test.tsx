/**
 * `/transcripts` first paint: the recent-sessions list and its facet rail
 * (Project 031, lane A / item A3).
 *
 * The page used to open on a grid of repo cards. It now opens on the reader's
 * own sessions, newest first, bucketed by calendar day, with repos demoted to
 * one facet on the left. These cases pin the parts of that which are claims
 * rather than styling: what is on screen at first paint, which header
 * affordances exist, that every one of the four list states is reachable with
 * the rail still visible, and that a facet actually re-queries the list.
 *
 * Both telemetry hooks are stubbed at the module seam (the pattern in
 * `_components/__tests__/sessions-list-repo-label.test.tsx`), and the sessions
 * stub records the options it was called with so facet wiring is observable.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import {
  UNATTRIBUTED_REPO_KEY,
  type SessionListResponse,
  type TelemetryApiError,
  type TelemetryRepo,
  type TelemetryReposResponse,
  type TelemetrySessionListRow,
  type UseTelemetrySessionCountOptions,
  type UseTelemetrySessionsOptions,
} from "@/lib/api/telemetry";

// ---------- Mocks ----------

const sessionsMutate = vi.fn();
const reposMutate = vi.fn();

/** Every `useTelemetrySessions(opts)` the list issued, in order. */
let sessionsCalls: UseTelemetrySessionsOptions[] = [];
/** Every orphan-count request the rail made, and what it answers. */
let countCalls: UseTelemetrySessionCountOptions[] = [];
let mockOrphanCount = 0;

let mockSessionsResult: {
  data?: SessionListResponse;
  error?: TelemetryApiError;
  isLoading: boolean;
  mutate: typeof sessionsMutate;
};

let mockReposResult: {
  data?: TelemetryReposResponse;
  error?: TelemetryApiError;
  isLoading: boolean;
  mutate: typeof reposMutate;
};

vi.mock("@/lib/api/telemetry", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/telemetry")>();
  return {
    ...actual,
    useTelemetryRepos: () => mockReposResult,
    useTelemetrySessionCount: (opts: UseTelemetrySessionCountOptions = {}) => {
      countCalls.push(opts);
      return { data: { count: mockOrphanCount }, error: undefined, isLoading: false };
    },
    useTelemetryTeam: () => ({
      data: { members: [{ user_id: "user-2", name: "Jordan" }] },
      error: undefined,
      isLoading: false,
    }),
    useTelemetrySessions: (opts: UseTelemetrySessionsOptions = {}) => {
      sessionsCalls.push(opts);
      return mockSessionsResult;
    },
    useTelemetrySessionTree: () => ({
      data: undefined,
      error: undefined,
      isLoading: false,
      mutate: () => {},
    }),
    useTelemetryMessageSearch: () => ({
      data: undefined,
      error: undefined,
      isLoading: false,
      mutate: () => {},
    }),
    useTelemetryRepoSpace: () => ({
      data: undefined,
      error: undefined,
      isLoading: false,
    }),
    useTelemetrySessionSpace: () => ({
      data: undefined,
      error: undefined,
      isLoading: false,
    }),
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

vi.mock("next/navigation", () => ({
  usePathname: () => "/transcripts",
}));

vi.mock("@/components/ui/scroll-area", () => ({
  ScrollArea: ({
    children,
    className,
  }: {
    children: React.ReactNode;
    className?: string;
  }) => <div className={className}>{children}</div>,
}));

import TranscriptsPage from "../page";

// ---------- Helpers ----------

function hoursAgo(hours: number): string {
  return new Date(Date.now() - hours * 60 * 60 * 1000).toISOString();
}

/** Noon *yesterday*, local — unambiguously the previous calendar day. */
/**
 * A time on today's LOCAL calendar day. Anchoring to the day rather than
 * `Date.now() - N hours` keeps the "Today" bucket stable when the suite
 * runs shortly after midnight (an hoursAgo(3) row is otherwise yesterday).
 */
function todayAt(hour: number): string {
  const d = new Date();
  d.setHours(hour, 0, 0, 0);
  return d.toISOString();
}

function noonYesterday(): string {
  const d = new Date();
  d.setDate(d.getDate() - 1);
  d.setHours(12, 0, 0, 0);
  return d.toISOString();
}

function makeSession(
  overrides: Partial<TelemetrySessionListRow> = {},
): TelemetrySessionListRow {
  return {
    id: "s1",
    tool: "claude",
    external_session_id: "ext-1",
    started_at: hoursAgo(1),
    last_event_at: hoursAgo(1),
    cwd: "/home/dev/code/neura",
    repo_owner: "abhirupghosh",
    repo_name: "neura",
    branch: "main",
    kind: "human_root",
    ...overrides,
  };
}

function makeRepo(overrides: Partial<TelemetryRepo> = {}): TelemetryRepo {
  return {
    repo_key: "neura",
    session_count: 3,
    last_event_at: null,
    tools: ["claude"],
    repo_full_name: "abhirupghosh/neura",
    repo_owner: "abhirupghosh",
    matched: true,
    ambiguous: false,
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

async function click(el: Element | null): Promise<void> {
  expect(el).toBeTruthy();
  await act(async () => {
    el?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

beforeEach(() => {
  sessionsCalls = [];
  countCalls = [];
  mockOrphanCount = 0;
  sessionsMutate.mockReset();
  reposMutate.mockReset();
  mockSessionsResult = {
    data: { sessions: [], next_cursor: null },
    error: undefined,
    isLoading: false,
    mutate: sessionsMutate,
  };
  mockReposResult = {
    data: { repos: [makeRepo()] },
    error: undefined,
    isLoading: false,
    mutate: reposMutate,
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

function dateHeadingEls(): HTMLElement[] {
  return Array.from(
    container.querySelectorAll("[data-testid='sessions-date-heading']"),
  );
}

/**
 * A heading reads "Today · 4" — the bucket label plus its size, the size in a
 * lighter span. Read the two apart, so a label assertion cannot silently
 * absorb a wrong count.
 */
function dateHeadings(): Array<{ label: string; count: string }> {
  return dateHeadingEls().map((el) => {
    const countEl = el.querySelector("span");
    return {
      label: (el.textContent ?? "")
        .replace(countEl?.textContent ?? "", "")
        .trim(),
      count: (countEl?.textContent ?? "").trim(),
    };
  });
}

function sessionRows(): HTMLElement[] {
  return Array.from(
    container.querySelectorAll("[data-testid='transcripts-session-row']"),
  );
}

function rail(): HTMLElement | null {
  return container.querySelector("[data-testid='session-facets']");
}

function lastSessionsCall(): UseTelemetrySessionsOptions {
  return sessionsCalls[sessionsCalls.length - 1];
}

function headerLinkTexts(): string[] {
  return Array.from(container.querySelectorAll("a")).map(
    (a) => a.textContent?.trim() ?? "",
  );
}

// ---------- Tests ----------

describe("/transcripts — first paint", () => {
  it("opens on session rows grouped by calendar day, newest bucket first", async () => {
    mockSessionsResult.data = {
      sessions: [
        makeSession({ id: "today-1", last_event_at: todayAt(11) }),
        makeSession({ id: "today-2", last_event_at: todayAt(9) }),
        makeSession({ id: "yesterday-1", last_event_at: noonYesterday() }),
        makeSession({ id: "old-1", last_event_at: hoursAgo(24 * 20) }),
      ],
      next_cursor: null,
    };
    await mount(<TranscriptsPage />);

    expect(dateHeadings()).toEqual([
      { label: "Today", count: "· 2" },
      { label: "Yesterday", count: "· 1" },
      { label: "Earlier", count: "· 1" },
    ]);
    // The header, not a card border, is the strongest line at a boundary.
    for (const el of dateHeadingEls()) {
      expect(el.className).toContain("border-b");
      // The bucket separator is punctuation, not content: without
      // `aria-hidden` a screen reader reads "TODAY middle dot 2" once per
      // band. Only the count is readable, matching `session-row.tsx`.
      const hidden = el.querySelector("[aria-hidden]");
      expect(hidden?.textContent).toBe("·");
    }
    expect(sessionRows()).toHaveLength(4);
    // A repo grid is not what this page is any more.
    expect(
      container.querySelector("[data-testid='transcripts-repo-card']"),
    ).toBeNull();
  });

  it("scrolls the page when the pointer is on a session card", async () => {
    // The list used to be a height-locked ScrollArea. Its viewport has
    // overscroll-none, so a wheel on a card moved that list and left the
    // page where it was. A card is not a scroller, so the wheel belongs to
    // the page.
    mockSessionsResult.data = {
      sessions: [makeSession({ id: "today-1", last_event_at: todayAt(11) })],
      next_cursor: null,
    };
    await mount(<TranscriptsPage />);

    const page = container.firstElementChild as HTMLElement;
    expect(page.classList.contains("h-full")).toBe(false);
    expect(page.classList.contains("min-h-0")).toBe(false);

    let node = sessionRows()[0]?.parentElement ?? null;
    while (node && node !== container) {
      for (const token of node.className.split(/\s+/)) {
        expect(token).not.toBe("flex-1");
        expect(token).not.toBe("h-full");
        expect(token).not.toBe("min-h-0");
        expect(token).not.toMatch(/^overflow(-y)?-(auto|scroll|hidden)$/);
        expect(token).not.toBe("overscroll-none");
      }
      node = node.parentElement;
    }
  });

  it("reads Sessions / the team's sessions by default, with no Graph link", async () => {
    await mount(<TranscriptsPage />);

    expect(container.querySelector("h1")?.textContent).toBe("Sessions");
    expect(container.textContent).toContain(
      "Coding sessions from everyone on the team — Claude Code, Codex, and Grok.",
    );
    expect(lastSessionsCall().scope).toBe("team");
    const scope = container.querySelector("[data-testid='transcripts-scope']");
    const scopeClasses = scope?.className.split(/\s+/) ?? [];
    expect(scopeClasses).toContain("w-fit");
    expect(scopeClasses).toContain("self-start");
    expect(scopeClasses).toContain("h-11");
    expect(scopeClasses).toContain("border-foreground/70");
    const team = container.querySelector("[data-testid='transcripts-scope-team']");
    expect(team?.className).toContain("bg-foreground");
    expect(team?.className).not.toContain("bg-primary-strong");
    const search = container.querySelector("[data-testid='transcripts-message-search']");
    expect(search?.parentElement?.className).toContain("border-foreground/70");
    await click(container.querySelector("[data-testid='transcripts-scope-mine']"));
    expect(container.textContent).toContain(
      "Your recent coding sessions from Claude Code, Codex, and Grok.",
    );
    expect(lastSessionsCall().scope).toBe("mine");
    // The 3D graph is an experiment, not a peer of the session list.
    expect(headerLinkTexts()).not.toContain("Graph");
    expect(container.querySelector("a[href='/transcripts/graph']")).toBeNull();
    // "View all sessions →" became a name for what the destination is.
    expect(headerLinkTexts()).toContain("Open as table");
    const tableLink = container.querySelector("a[href='/transcripts/all']");
    const tableClasses = tableLink?.className.split(/\s+/) ?? [];
    expect(tableClasses).toContain("h-9");
    expect(tableClasses).toContain("w-fit");
    expect(tableClasses).toContain("self-start");
    expect(tableClasses).toContain("border");
    expect(tableClasses).toContain("border-foreground/70");
    expect(tableClasses).not.toContain("underline");
    expect(container.textContent).not.toContain("View all sessions →");
    expect(
      container.querySelector("a[href='/transcripts/all']"),
    ).not.toBeNull();
  });

  it("names the first tab Recent, alongside Analytics", async () => {
    await mount(<TranscriptsPage />);
    const tabs = Array.from(container.querySelectorAll("[role='tab']")).map(
      (t) => t.textContent?.trim(),
    );
    expect(tabs).toEqual(["Recent", "Analytics"]);
    expect(container.querySelector("[role='tab']")?.className).toContain("h-11");
  });

  it("defaults the list to the 30-day window with children folded in", async () => {
    await mount(<TranscriptsPage />);
    const call = lastSessionsCall();
    expect(call.rollUpChildren).toBe(true);
    expect(call.tool).toBeUndefined();
    expect(call.repoKey).toBeUndefined();
    expect(call.hasErrors).toBe(false);
    expect(call.hasIssueRef).toBe(false);

    const elapsedDays =
      (Date.now() - new Date(call.since!).getTime()) / (24 * 60 * 60 * 1000);
    expect(elapsedDays).toBeGreaterThan(29.9);
    expect(elapsedDays).toBeLessThan(30.1);

    // …and the rail says so.
    expect(
      container
        .querySelector("[data-testid='session-facet-date-30']")
        ?.getAttribute("aria-checked"),
    ).toBe("true");
  });
});

describe("/transcripts — facet rail", () => {
  it("renders every facet section, with Person locked to You", async () => {
    mockReposResult.data = {
      repos: [
        makeRepo(),
        makeRepo({
          repo_key: "scratch",
          repo_full_name: null,
          repo_owner: null,
          matched: false,
        }),
        makeRepo({
          repo_key: UNATTRIBUTED_REPO_KEY,
          repo_full_name: null,
          repo_owner: null,
          matched: false,
        }),
      ],
    };
    await mount(<TranscriptsPage />);

    // Repo — linked first, unresolvable keys behind a collapsed disclosure
    // that counts them (the unattributed bucket rides along).
    const notLinked = container.querySelector(
      "[data-testid='session-facet-not-linked']",
    ) as HTMLDetailsElement | null;
    // The count is its own span now, so read the label and the count apart
    // rather than matching the summary's concatenated text. It is in
    // sessions, like every count above it in the rail: two unlinked repos
    // of three sessions each, not "2".
    expect(notLinked?.querySelector("summary")?.textContent).toContain(
      "Not linked",
    );
    expect(
      notLinked?.querySelector("[data-testid='session-facet-not-linked-count']")
        ?.textContent,
    ).toBe("6");
    expect(notLinked?.open).toBeFalsy();

    // Person — under the default Team scope, every teammate is selectable.
    expect(
      container.querySelector("[data-testid='session-facet-person-all']")?.textContent,
    ).toBe("Everyone");
    expect(
      container.querySelector("[data-testid='session-facet-person-member']")?.textContent,
    ).toBe("Jordan");

    for (const testId of [
      "session-facet-tool-all",
      "session-facet-tool-claude",
      "session-facet-tool-codex",
      "session-facet-tool-grok",
      "session-facet-has-errors",
      "session-facet-has-issue-ref",
      "session-facet-show-orphans",
      "session-facet-date-1",
      "session-facet-date-7",
      "session-facet-date-30",
      "session-facet-date-all",
    ]) {
      expect(
        container.querySelector(`[data-testid='${testId}']`),
        testId,
      ).not.toBeNull();
    }
  });

  it("shows counts on the repo facet only", async () => {
    // `/repos` is unfiltered, so its counts are honest. Nothing else on the
    // rail has a number it could tell the truth with.
    await mount(<TranscriptsPage />);
    expect(
      container.querySelector("[data-testid='session-facet-repo']")?.textContent,
    ).toContain("3");
    expect(
      container.querySelector("[data-testid='session-facet-tool-claude']")
        ?.textContent,
    ).toBe("Claude");
  });

  it("re-queries the list with repo_key when a repo facet is picked", async () => {
    await mount(<TranscriptsPage />);
    expect(lastSessionsCall().repoKey).toBeUndefined();

    await click(container.querySelector("[data-testid='session-facet-repo']"));

    expect(lastSessionsCall().repoKey).toBe("neura");
  });

  it("re-queries with tool, the error/issue toggles and the date window", async () => {
    await mount(<TranscriptsPage />);

    await click(
      container.querySelector("[data-testid='session-facet-tool-codex']"),
    );
    expect(lastSessionsCall().tool).toBe("codex");

    await click(
      container.querySelector("[data-testid='session-facet-has-errors']"),
    );
    expect(lastSessionsCall().hasErrors).toBe(true);

    await click(
      container.querySelector("[data-testid='session-facet-has-issue-ref']"),
    );
    expect(lastSessionsCall().hasIssueRef).toBe(true);

    await click(
      container.querySelector("[data-testid='session-facet-date-all']"),
    );
    expect(lastSessionsCall().since).toBeUndefined();
  });

  it("never lists agent runs; only those with no captured parent, on request", async () => {
    mockOrphanCount = 4;
    await mount(<TranscriptsPage />);
    const orphansToggle = () =>
      container.querySelector(
        "[data-testid='session-facet-show-orphans']",
      ) as HTMLInputElement | null;
    // There is no "show subagent runs" any more: an agent run with a parent
    // on record lives on that parent's page, never in this list.
    expect(
      container.querySelector("[data-testid='session-facet-show-subagent-runs']"),
    ).toBeNull();
    expect(orphansToggle()?.checked).toBe(false);
    expect(lastSessionsCall().rollUpChildren).toBe(true);
    expect(lastSessionsCall().orphans).toBe(false);
    // The rail says how many runs have no parent page, so none is lost.
    expect(
      container.querySelector("[data-testid='session-facet-show-orphans-count']")
        ?.textContent,
    ).toBe("4");

    await click(orphansToggle());
    // Still roots only: the view swaps to the orphans, it does not unfold.
    expect(lastSessionsCall().rollUpChildren).toBe(true);
    expect(lastSessionsCall().orphans).toBe(true);
  });

  it("counts the orphans under the same facets as the list it opens", async () => {
    // F7: an all-time, unfaceted number beside the toggle promised a list
    // the toggle never opened.
    await mount(<TranscriptsPage />);
    await click(container.querySelector("[data-testid='session-facet-tool-codex']"));
    await click(container.querySelector("[data-testid='session-facet-has-errors']"));

    const count = countCalls.at(-1)!;
    const list = lastSessionsCall();
    expect(count.orphans).toBe(true);
    expect(count.tool).toBe(list.tool);
    expect(count.since).toBe(list.since);
    expect(count.hasErrors).toBe(list.hasErrors);
    expect(count.hasIssueRef).toBe(list.hasIssueRef);
    expect(count.repoKey).toBe(list.repoKey);
    expect(count.scope).toBe("team");
  });

  it("counts the non-default facets on the small-screen disclosure", async () => {
    await mount(<TranscriptsPage />);
    const toggle = () =>
      container.querySelector("[data-testid='session-facets-mobile-toggle']");
    expect(toggle()?.textContent).toBe("Filters");

    await click(
      container.querySelector("[data-testid='session-facet-tool-grok']"),
    );
    expect(toggle()?.textContent).toContain("Filters (1)");
  });
});

describe("/transcripts — list states", () => {
  it("renders a skeleton with the rail while the first page is in flight", async () => {
    mockSessionsResult = {
      data: undefined,
      error: undefined,
      isLoading: true,
      mutate: sessionsMutate,
    };
    await mount(<TranscriptsPage />);

    expect(container.querySelectorAll(".animate-pulse").length).toBeGreaterThan(
      0,
    );
    expect(sessionRows()).toHaveLength(0);
    expect(rail()).not.toBeNull();
  });

  it("offers the install path when the unfiltered list is empty", async () => {
    await mount(<TranscriptsPage />);
    // The page opens on a 30-day window, so "unfiltered" means widening the
    // Date facet to All first. That is the only state in which an empty list
    // really does mean "no sessions have ever been ingested".
    await click(
      container.querySelector("[data-testid='session-facet-date-all']"),
    );

    expect(container.textContent).toContain("No team sessions yet.");
    expect(container.textContent).toContain("Install instructions");
    expect(
      container.querySelector("[data-testid='transcripts-filtered-empty']"),
    ).toBeNull();
    expect(rail()).not.toBeNull();
  });

  it("blames the default window — not the daemon — when it is the only narrowing", async () => {
    // The regression this pins: `countActiveFacets` deliberately does not
    // count the default 30-day window, so a reader whose newest session was
    // 45 days ago was told to "Install the code-telemetry daemon" while the
    // rail showed "30d" selected and one click would have shown their
    // sessions. Nothing covered it — the filtered-empty case below flips a
    // non-default facet.
    await mount(<TranscriptsPage />);

    const empty = container.querySelector(
      "[data-testid='transcripts-filtered-empty']",
    );
    expect(empty).not.toBeNull();
    expect(empty?.getAttribute("data-window-only")).toBe("true");
    expect(empty?.className).toContain("bg-card");
    expect(empty?.className).toContain("border-foreground/70");
    const emptyClasses = empty?.className.split(/\s+/) ?? [];
    expect(emptyClasses).not.toContain("flex-1");
    expect(emptyClasses).not.toContain("justify-center");
    expect(emptyClasses).not.toContain("min-h-[calc(100dvh-18rem)]");
    expect(emptyClasses).not.toContain("md:min-h-[calc(100dvh-18rem)]");
    expect(emptyClasses).not.toContain("max-w-md");
    expect(
      container.querySelector("[data-testid='session-facets-mobile-date-30']"),
    ).toBeNull();
    expect(
      container.querySelector("[data-testid='session-facets-mobile-window']"),
    ).toBeNull();
    expect(container.textContent).toContain("No sessions in the last 30 days.");
    expect(container.textContent).not.toContain("Install instructions");

    // …and the recovery is offered rather than left to the reader to find.
    await click(
      container.querySelector("[data-testid='transcripts-show-all-time']"),
    );
    expect(lastSessionsCall().since).toBeUndefined();
    expect(container.textContent).toContain("No team sessions yet.");
  });

  it("blames the filters — not the daemon — when a filtered list is empty", async () => {
    await mount(<TranscriptsPage />);
    await click(
      container.querySelector("[data-testid='session-facet-tool-grok']"),
    );

    expect(container.textContent).toContain("Nothing matches these filters.");
    // The install prompt would be a lie here: the rows exist, they're filtered.
    expect(container.textContent).not.toContain("No team sessions yet.");
    expect(rail()).not.toBeNull();

    // Clearing restores the default query — which still carries the default
    // window, so the honest empty state is the window one, not the install
    // prompt.
    await click(
      container.querySelector("[data-testid='transcripts-clear-filters']"),
    );
    expect(lastSessionsCall().tool).toBeUndefined();
    expect(container.textContent).toContain("No sessions in the last 30 days.");
    expect(container.textContent).not.toContain("Install instructions");
  });

  it("keeps the rail on screen when the list errors, and retries in place", async () => {
    mockSessionsResult = {
      data: undefined,
      error: { status: 500, message: "boom" } as TelemetryApiError,
      isLoading: false,
      mutate: sessionsMutate,
    };
    await mount(<TranscriptsPage />);

    expect(container.textContent).toContain("Failed to load transcripts");
    expect(rail()).not.toBeNull();

    // The message wraps at word boundaries and clamps to one line; `break-all`
    // used to split it mid-word. The clamped remainder stays reachable via the
    // title, so clamping costs no information.
    const errorMessage = Array.from(container.querySelectorAll("p")).find(
      (p) => p.textContent === "boom",
    );
    expect(errorMessage).toBeTruthy();
    expect(errorMessage?.className).toContain("line-clamp-1");
    expect(errorMessage?.className).toContain("break-words");
    expect(errorMessage?.className).not.toContain("break-all");
    expect(errorMessage?.getAttribute("title")).toBe("boom");

    await click(
      container.querySelector(
        "[data-testid='transcripts-sessions-error-retry']",
      ),
    );
    expect(sessionsMutate).toHaveBeenCalledTimes(1);
  });
});

describe("/transcripts — the repo rollup is secondary", () => {
  /**
   * The session list has its own hook and its own error state. A failure of
   * `/telemetry/repos` — which only feeds the Repo facet — must never stand in
   * front of it. It used to: `reposFailed` rendered "Failed to load repos"
   * *instead of* `<SessionsList>`, so a reader whose rollup 500'd (the
   * `telemetry_session_repos` UNION is an unindexed group-by over every
   * session they own, and it can time out) saw an empty column while their
   * sessions sat there fetched and fine.
   */
  it("still renders the session list when the repos fetch fails", async () => {
    mockSessionsResult = {
      data: { sessions: [makeSession()], next_cursor: null },
      error: undefined,
      isLoading: false,
      mutate: sessionsMutate,
    };
    mockReposResult = {
      data: undefined,
      error: { status: 500, message: "boom" } as TelemetryApiError,
      isLoading: false,
      mutate: reposMutate,
    };
    await mount(<TranscriptsPage />);

    expect(sessionRows()).toHaveLength(1);
    // The failure is disclosed where it actually costs the reader something:
    // inside the Repo facet, next to the control it disabled.
    expect(
      rail()?.querySelector("[data-testid='session-facet-repo-error']"),
    ).not.toBeNull();
    await click(
      container.querySelector("[data-testid='transcripts-repos-error-retry']"),
    );
    expect(reposMutate).toHaveBeenCalledTimes(1);
  });

  it("still renders the session list while repo grouping is rolling out", async () => {
    mockSessionsResult = {
      data: { sessions: [makeSession()], next_cursor: null },
      error: undefined,
      isLoading: false,
      mutate: sessionsMutate,
    };
    mockReposResult = {
      data: undefined,
      error: { status: 404, message: "not found" } as TelemetryApiError,
      isLoading: false,
      mutate: reposMutate,
    };
    await mount(<TranscriptsPage />);

    expect(sessionRows()).toHaveLength(1);
    expect(container.textContent).toContain("Repo grouping is rolling out");
    // A 404 is not retryable — there is nothing there yet to retry.
    expect(
      container.querySelector("[data-testid='transcripts-repos-error-retry']"),
    ).toBeNull();
  });
});
