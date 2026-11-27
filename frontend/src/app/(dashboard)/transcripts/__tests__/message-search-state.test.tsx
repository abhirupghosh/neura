/**
 * The cross-session search panel on `/transcripts`, plus the repo-rail retry.
 *
 * Search runs over the redacted L1 session text and returns one hit per
 * session FAMILY: the root's subject as the title, its owner (team scope is
 * the default), and the best-matching messages with highlight spans. The
 * backend reports `body_scan: "complete" | "timed_out" | "skipped" |
 * "unavailable"`; a timed-out query must never be told "no messages match".
 *
 * Harness mirrors `repo-card.test.tsx` (createRoot + act, next/link and
 * next/navigation mocked for happy-dom, telemetry hooks stubbed).
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import {
  type SessionMessageSearchResponse,
  type TelemetryMessageSearchHit,
  type TelemetryRepo,
  type TelemetryReposResponse,
  type TelemetryApiError,
  type UseTelemetryMessageSearchOptions,
} from "@/lib/api/telemetry";

// ---------- Mocks ----------

const reposMutate = vi.fn();
const searchMutate = vi.fn();

/** Every `useTelemetryRepos(opts)` / `useTelemetrySessions(opts)` call, in order. */
let reposCalls: Array<Record<string, unknown>> = [];
let sessionsCalls: Array<Record<string, unknown>> = [];

/** Every `useTelemetryMessageSearch(q, opts)` the panel issued, in order. */
let messageSearchCalls: UseTelemetryMessageSearchOptions[] = [];

/**
 * Optional per-render responder, so a test can hand back a *different* page
 * per `{cursor, days}` the way the real hook would. When null every render
 * gets the single `mockMessageSearchResult`.
 */
let mockMessageSearchResolver:
  | ((opts: UseTelemetryMessageSearchOptions) => SessionMessageSearchResponse)
  | null = null;

/**
 * Like `mockMessageSearchResolver`, but answers the whole hook state per page,
 * so a later page can be in flight (`data` undefined) or fail.
 */
let mockMessageSearchStateResolver:
  | ((opts: UseTelemetryMessageSearchOptions) => {
      data?: SessionMessageSearchResponse;
      error?: TelemetryApiError;
      isLoading: boolean;
    })
  | null = null;

let mockReposResult: {
  data?: TelemetryReposResponse;
  error?: TelemetryApiError;
  isLoading: boolean;
  mutate: typeof reposMutate;
};

const teamMutate = vi.fn();

let mockTeamResult: {
  data?: { members: Array<{ user_id: string; name: string }> };
  error?: TelemetryApiError;
  isLoading: boolean;
  mutate: typeof teamMutate;
};

let mockMessageSearchResult: {
  data?: SessionMessageSearchResponse;
  error?: TelemetryApiError;
  isLoading: boolean;
  mutate: typeof searchMutate;
};

vi.mock("@/lib/api/telemetry", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/telemetry")>();
  return {
    ...actual,
    useTelemetrySessionCount: () => ({ data: { count: 0 }, error: undefined, isLoading: false }),
    useTelemetryRepos: (opts: Record<string, unknown> = {}) => {
      reposCalls.push(opts);
      return mockReposResult;
    },
    useTelemetryTeam: () => mockTeamResult,
    useTelemetryMessageSearch: (
      _q: string,
      opts: UseTelemetryMessageSearchOptions = {},
    ) => {
      messageSearchCalls.push(opts);
      if (mockMessageSearchStateResolver) {
        return { ...mockMessageSearchStateResolver(opts), mutate: searchMutate };
      }
      if (mockMessageSearchResolver) {
        return {
          data: mockMessageSearchResolver(opts),
          error: undefined,
          isLoading: false,
          mutate: searchMutate,
        };
      }
      return mockMessageSearchResult;
    },
    // The landing body is the recent-sessions list now (Project 031). Stub it
    // so these cases stay about the search panel and never hit the network.
    useTelemetrySessions: (opts: Record<string, unknown> = {}) => {
      sessionsCalls.push(opts);
      return {
        data: { sessions: [], next_cursor: null },
        error: undefined,
        isLoading: false,
        mutate: () => {},
      };
    },
    useTelemetrySessionTree: () => ({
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

// The panel's Retry has to revalidate a key it is not currently bound to, so
// it reaches for SWR's global mutate. Capture the calls.
const globalMutate = vi.fn();
vi.mock("swr", async (importOriginal) => {
  const actual = await importOriginal<typeof import("swr")>();
  return { ...actual, mutate: (...args: unknown[]) => globalMutate(...args) };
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

function makeRepo(overrides: Partial<TelemetryRepo> = {}): TelemetryRepo {
  return {
    repo_key: "neura",
    session_count: 3,
    last_event_at: null,
    tools: ["claude"],
    repo_full_name: null,
    repo_owner: null,
    matched: false,
    ambiguous: false,
    ...overrides,
  };
}

function makeHit(
  overrides: Partial<TelemetryMessageSearchHit> = {},
): TelemetryMessageSearchHit {
  return {
    session: {
      id: "s1",
      user_id: "user-2",
      owner_name: "Jordan",
      tool: "claude",
      external_session_id: "ext-1",
      started_at: "2026-06-02T12:00:00Z",
      last_event_at: "2026-06-02T12:05:00Z",
      cwd: "/repo",
      repo_owner: "abhirupghosh",
      repo_name: "neura",
      branch: "main",
      kind: "human_root",
      nick: null,
      parent_external_id: null,
      first_prompt_preview: "Fix the alembic lock",
    },
    family_root_session_id: "s1",
    event_id: "e1",
    seq: 3,
    event_type: "user_message",
    speaker: "parent_agent",
    occurred_at: "2026-06-02T12:01:00Z",
    snippet: "please inspect this payload",
    highlights: [{ offset: 7, length: 7 }],
    match_count: 4,
    session_count: 2,
    matches: [
      {
        session_id: "child-1",
        seq: 12,
        event_id: "e12",
        speaker: "parent_agent",
        occurred_at: "2026-06-02T12:01:00Z",
        snippet: "please inspect this payload",
        highlights: [{ offset: 7, length: 7 }],
        is_root: false,
        kind: "spawned_subagent",
        parent_external_id: "ext-1",
      },
      {
        session_id: "s1",
        seq: 3,
        event_id: "e3",
        speaker: "human",
        occurred_at: "2026-06-02T12:00:30Z",
        snippet: "🎉 inspect it",
        highlights: [{ offset: 3, length: 7 }],
        is_root: true,
        kind: "human_root",
        parent_external_id: null,
      },
    ],
    hostname: "dev-mbp",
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
  reposMutate.mockReset();
  searchMutate.mockReset();
  globalMutate.mockReset();
  messageSearchCalls = [];
  reposCalls = [];
  sessionsCalls = [];
  mockMessageSearchResolver = null;
  mockMessageSearchStateResolver = null;
  teamMutate.mockReset();
  mockTeamResult = {
    data: {
      members: [
        { user_id: "user-1", name: "Abhirup" },
        { user_id: "user-2", name: "Jordan" },
      ],
    },
    error: undefined,
    isLoading: false,
    mutate: teamMutate,
  };
  mockReposResult = {
    data: { repos: [makeRepo()] },
    error: undefined,
    isLoading: false,
    mutate: reposMutate,
  };
  mockMessageSearchResult = {
    data: undefined,
    error: undefined,
    isLoading: false,
    mutate: searchMutate,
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

/** Drive the debounced (450ms) search field so the hit list mounts. */
async function typeMessageSearch(value: string): Promise<void> {
  const input = container.querySelector(
    "[data-testid='transcripts-message-search']",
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
    await new Promise((resolve) => setTimeout(resolve, 500));
  });
}

async function click(el: Element | null): Promise<void> {
  expect(el).toBeTruthy();
  await act(async () => {
    el?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

function partialNotice(): HTMLElement | null {
  return container.querySelector(
    "[data-testid='transcripts-message-search-partial']",
  );
}

async function searchWith(
  response: SessionMessageSearchResponse,
): Promise<void> {
  mockMessageSearchResult = {
    data: response,
    error: undefined,
    isLoading: false,
    mutate: searchMutate,
  };
  await mount(<TranscriptsPage />);
  await typeMessageSearch("inspect");
}

function countText(): string | undefined {
  return (
    container.querySelector(
      "[data-testid='transcripts-message-search-count']",
    )?.textContent ?? undefined
  );
}

// ---------- Tests ----------

describe("cross-session search — family hits", () => {
  it("renders the family title, owner, and highlighted matches with deep links", async () => {
    await searchWith({ hits: [makeHit()], next_cursor: null, body_scan: "complete", total: 1 });

    const hit = container.querySelector("[data-testid='transcripts-message-search-hit']");
    expect(hit).not.toBeNull();
    expect(hit?.querySelector("[data-testid='search-hit-owner']")?.textContent).toBe("Jordan");
    const title = hit?.querySelector("[data-testid='search-hit-title']");
    expect(title?.textContent).toBe("Fix the alembic lock");
    expect(title?.getAttribute("href")).toBe("/transcripts/s1?q=inspect");
    expect(hit?.querySelector("[data-testid='search-hit-sessions']")?.textContent).toBe(
      "matches in 2 sessions",
    );

    const matches = Array.from(hit!.querySelectorAll("[data-testid='search-hit-match']"));
    expect(matches).toHaveLength(2);
    // A subagent's message opens the subagent's own transcript at its event.
    expect(matches[0].getAttribute("href")).toBe(
      "/transcripts/agents/child-1?seq=12&q=inspect",
    );
    expect(matches[0].textContent).toContain("Brief · subagent");
    expect(matches[1].getAttribute("href")).toBe("/transcripts/s1?seq=3&q=inspect");
    // Spans are UTF-16 offsets: the astral emoji before the match counts two.
    const marks = Array.from(hit!.querySelectorAll("[data-testid='search-highlight']"));
    expect(marks.map((m) => m.textContent)).toEqual(["inspect", "inspect"]);
    expect(hit?.textContent).toContain("2 more matching messages in this session family");

    expect(countText()).toBe("1 session");
  });

  it("surfaces a child's match under its root and names which child", async () => {
    // A hit inside an agent run is never a card of its own: it is a match
    // inside its root's card, labelled with the run's agent name.
    const hit = makeHit();
    await searchWith({
      hits: [
        makeHit({
          matches: [
            { ...hit.matches![0], nick: "explore" },
            // A Claude subagent transcript is stored as `human_root`; its
            // kind says nothing, so it still reads "subagent".
            { ...hit.matches![0], session_id: "child-2", seq: 13, kind: "human_root" },
          ],
        }),
      ],
      next_cursor: null,
      body_scan: "complete",
      total: 1,
    });

    const cards = container.querySelectorAll("[data-testid='transcripts-message-search-hit']");
    expect(cards).toHaveLength(1);
    const matches = Array.from(container.querySelectorAll("[data-testid='search-hit-match']"));
    expect(matches[0].textContent).toContain("Brief · explore");
    expect(matches[1].textContent).toContain("Brief · subagent");
    expect(container.querySelector("[data-testid='search-hit-orphan']")).toBeNull();
  });

  it("marks a family whose root has no captured parent", async () => {
    const hit = makeHit();
    await searchWith({
      hits: [makeHit({ session: { ...hit.session, orphan_reason: "automated" } })],
      next_cursor: null,
      body_scan: "complete",
      total: 1,
    });

    const mark = container.querySelector("[data-testid='search-hit-orphan']");
    expect(mark?.textContent).toBe("automated");
    expect(mark?.getAttribute("title")).toContain("names no session");
  });

  it("deep-links each match with its highlighted words, never the query's operators", async () => {
    mockMessageSearchResult = {
      data: {
        hits: [
          makeHit({
            matches: [
              {
                ...makeHit().matches![0],
                snippet: "moved the cache to Valkey",
                highlights: [{ offset: 19, length: 6 }],
              },
              {
                ...makeHit().matches![1],
                snippet: "🎉 redis timed out, redis again",
                highlights: [
                  { offset: 3, length: 5 },
                  { offset: 20, length: 5 },
                ],
              },
            ],
          }),
        ],
        next_cursor: null,
        body_scan: "complete",
      },
      error: undefined,
      isLoading: false,
      mutate: searchMutate,
    };
    await mount(<TranscriptsPage />);
    await typeMessageSearch("redis or valkey -wip");

    const hit = container.querySelector("[data-testid='transcripts-message-search-hit']");
    // The title opens the root, so it carries the root match's words.
    expect(hit?.querySelector("[data-testid='search-hit-title']")?.getAttribute("href")).toBe(
      "/transcripts/s1?q=redis",
    );
    const matches = Array.from(hit!.querySelectorAll("[data-testid='search-hit-match']"));
    expect(matches.map((m) => m.getAttribute("href"))).toEqual([
      "/transcripts/agents/child-1?seq=12&q=Valkey",
      "/transcripts/s1?seq=3&q=redis",
    ]);
  });

  it("falls back to the flat best-match fields for an older backend", async () => {
    const legacy: TelemetryMessageSearchHit = {
      ...makeHit(),
      matches: undefined,
      highlights: undefined,
      match_count: 1,
      session_count: 1,
    };
    await searchWith({
      hits: [legacy],
      next_cursor: null,
      body_scan: "complete",
    });

    const match = container.querySelector("[data-testid='search-hit-match']");
    expect(match?.getAttribute("href")).toBe("/transcripts/s1?seq=3&q=inspect");
    expect(match?.querySelector("[data-testid='search-highlight']")?.textContent).toBe(
      "inspect",
    );
  });

  it("titles a family by its digest and shows the digest's matching snippet", async () => {
    const withDigest = makeHit({
      session: {
        ...makeHit().session,
        digest_title: "Repair the alembic lock",
        digest_outcome: "shipped",
      },
      digest: {
        title: "Repair the alembic lock",
        outcome: "shipped",
        matched: true,
        snippet: "Repair the alembic lock",
        highlights: [{ offset: 11, length: 7 }],
      },
    });
    await searchWith({ hits: [withDigest], next_cursor: null, body_scan: "complete", total: 1 });

    const hit = container.querySelector("[data-testid='transcripts-message-search-hit']");
    const title = hit?.querySelector("[data-testid='search-hit-title']");
    expect(title?.textContent).toBe("Repair the alembic lock");
    expect(title?.getAttribute("title")).toBe("Prompt: Fix the alembic lock");
    expect(hit?.querySelector("[data-testid='digest-outcome']")?.textContent).toBe("Shipped");
    const digest = hit?.querySelector("[data-testid='search-hit-digest']");
    expect(digest?.getAttribute("href")).toBe("/transcripts/s1?q=inspect");
    expect(digest?.querySelector("[data-testid='search-highlight']")?.textContent).toBe(
      "alembic",
    );
    // The messages still list under it.
    expect(hit?.querySelectorAll("[data-testid='search-hit-match']")).toHaveLength(2);
  });

  it("a family matching only in its digest lists no messages to jump to", async () => {
    const digestOnly = makeHit({
      session: { ...makeHit().session, digest_title: "Rebuild the flywheel cache" },
      event_id: null,
      seq: -1,
      event_type: "digest",
      speaker: null,
      snippet: "Rebuild the flywheel cache",
      match_count: 0,
      session_count: 0,
      matches: [],
      digest: {
        title: "Rebuild the flywheel cache",
        outcome: "partial",
        matched: true,
        snippet: "Rebuild the flywheel cache",
        highlights: [{ offset: 12, length: 8 }],
      },
    });
    await searchWith({ hits: [digestOnly], next_cursor: null, body_scan: "complete", total: 1 });

    const hit = container.querySelector("[data-testid='transcripts-message-search-hit']");
    expect(hit?.querySelector("[data-testid='search-hit-digest']")).not.toBeNull();
    expect(hit?.querySelectorAll("[data-testid='search-hit-match']")).toHaveLength(0);
    // Never a `?seq=-1` link.
    expect(hit?.innerHTML).not.toContain("seq=-1");
    // No match to lead with: the title and the digest row carry the digest's
    // highlighted words, never the query's operators.
    expect(hit?.querySelector("[data-testid='search-hit-title']")?.getAttribute("href")).toBe(
      "/transcripts/s1?q=flywheel",
    );
    expect(hit?.querySelector("[data-testid='search-hit-digest']")?.getAttribute("href")).toBe(
      "/transcripts/s1?q=flywheel",
    );
  });

  it("a digest-only hit with no snippet still links to no message", async () => {
    // The backend sends `snippet: hit.digest.snippet or None`: a digest that
    // matched without a headline must not turn into a synthetic match.
    const digestOnly = makeHit({
      session: { ...makeHit().session, digest_title: "Rebuild the flywheel cache" },
      event_id: null,
      seq: -1,
      event_type: "digest",
      speaker: null,
      snippet: "Rebuild the flywheel cache",
      match_count: 0,
      session_count: 0,
      matches: [],
      digest: { title: "Rebuild the flywheel cache", outcome: "partial", matched: true, snippet: null },
    });
    await searchWith({ hits: [digestOnly], next_cursor: null, body_scan: "complete", total: 1 });

    const hit = container.querySelector("[data-testid='transcripts-message-search-hit']");
    expect(hit?.querySelector("[data-testid='search-hit-title']")?.textContent).toBe(
      "Rebuild the flywheel cache",
    );
    expect(hit?.querySelector("[data-testid='search-hit-digest']")).toBeNull();
    expect(hit?.querySelectorAll("[data-testid='search-hit-match']")).toHaveLength(0);
    expect(hit?.innerHTML).not.toContain("seq=-1");
    // No words to carry at all: the title falls back to the query.
    expect(hit?.querySelector("[data-testid='search-hit-title']")?.getAttribute("href")).toBe(
      "/transcripts/s1?q=inspect",
    );
  });

  it("searches the team by default and sends the rail's facets", async () => {
    await searchWith({ hits: [], next_cursor: null, body_scan: "complete" });

    const first = messageSearchCalls[messageSearchCalls.length - 1];
    expect(first.scope).toBe("team");
    expect(first.userId).toBeUndefined();

    // Facets keep working while searching: pick a teammate and a speaker.
    const jordan = Array.from(
      container.querySelectorAll("[data-testid='session-facet-person-member']"),
    ).find((el) => el.textContent === "Jordan");
    await click(jordan ?? null);
    await click(container.querySelector("[data-testid='session-facet-speaker-human']"));
    await click(container.querySelector("[data-testid='session-facet-has-issue-ref']"));

    const last = messageSearchCalls[messageSearchCalls.length - 1];
    expect(last.userId).toBe("user-2");
    expect(last.speakers).toEqual(["human"]);
    expect(last.hasPr).toBe(true);
    expect(last.cursor).toBeUndefined();
  });

  it("Mine narrows the search, the list and the repo rail together", async () => {
    await mount(<TranscriptsPage />);
    expect(sessionsCalls[sessionsCalls.length - 1].scope).toBe("team");
    expect(reposCalls[reposCalls.length - 1].scope).toBe("team");

    await click(container.querySelector("[data-testid='transcripts-scope-mine']"));
    expect(sessionsCalls[sessionsCalls.length - 1].scope).toBe("mine");
    expect(reposCalls[reposCalls.length - 1].scope).toBe("mine");
    // Under Mine the Person facet is the locked "You" chip again.
    expect(container.querySelector("[data-testid='session-facet-person']")).not.toBeNull();

    await typeMessageSearch("inspect");
    expect(messageSearchCalls[messageSearchCalls.length - 1].scope).toBe("mine");
  });
});

describe("cross-session search — index catching up", () => {
  it("says results may be incomplete while sessions are re-indexed", async () => {
    await searchWith({
      hits: [makeHit()],
      next_cursor: null,
      body_scan: "partial",
      stale_sessions: 12,
      total: 1,
    });

    const notice = container.querySelector(
      "[data-testid='transcripts-message-search-indexing']",
    );
    expect(notice?.textContent).toContain("may be incomplete");
    expect(notice?.textContent).toContain(
      "12 sessions are being re-indexed under newer redaction rules",
    );
    // Not a timeout: no "narrow your query" notice, nothing to retry.
    expect(partialNotice()).toBeNull();
    expect(countText()).toContain("(partial)");
  });

  it("never says nobody matched while the index is catching up", async () => {
    await searchWith({ hits: [], next_cursor: null, body_scan: "partial", stale_sessions: 3 });

    const empty = container.querySelector("[data-testid='transcripts-message-search-empty']");
    expect(empty?.textContent).toContain("not indexed yet");
    expect(empty?.textContent).not.toContain("No messages match");
  });

  it("names unindexed activity and when the index last ran", async () => {
    const indexedThrough = new Date(Date.now() - 20 * 60_000).toISOString();
    await searchWith({
      hits: [makeHit()],
      next_cursor: null,
      body_scan: "partial",
      stale_sessions: 0,
      pending_sessions: 1,
      indexed_through: indexedThrough,
      total: 1,
    });

    const notice = container.querySelector(
      "[data-testid='transcripts-message-search-indexing']",
    );
    expect(notice?.textContent).toContain("1 session has activity not indexed yet");
    expect(notice?.textContent).not.toContain("re-indexed");
    expect(notice?.textContent).toContain("Indexed through");
    expect(notice?.textContent).toContain("indexed hourly");
  });

  it("names session digests awaiting re-redaction", async () => {
    await searchWith({
      hits: [makeHit()],
      next_cursor: null,
      body_scan: "partial",
      stale_sessions: 0,
      pending_sessions: 0,
      stale_digests: 2,
      capped: false,
      total: 1,
    });

    const notice = container.querySelector(
      "[data-testid='transcripts-message-search-indexing']",
    );
    expect(notice?.textContent).toContain(
      "2 session digests are being re-redacted under newer rules",
    );
    expect(notice?.textContent).not.toContain("re-indexed");
    expect(notice?.textContent).not.toContain("not indexed yet");
  });

  it("an empty digest-only gap blames the digests, not unindexed sessions", async () => {
    await searchWith({
      hits: [],
      next_cursor: null,
      body_scan: "partial",
      stale_sessions: 0,
      pending_sessions: 0,
      stale_digests: 1,
    });

    const notice = container.querySelector(
      "[data-testid='transcripts-message-search-indexing']",
    );
    expect(notice?.textContent).toContain("1 session digest is being re-redacted");
    const empty = container.querySelector("[data-testid='transcripts-message-search-empty']");
    expect(empty?.textContent).toContain("session digests are being re-redacted");
    expect(empty?.textContent).not.toContain("not indexed yet");
    expect(empty?.textContent).not.toContain("No messages match");
  });

  it("says a capped query matched more than one search ranks", async () => {
    await searchWith({ hits: [], next_cursor: null, body_scan: "partial", capped: true });

    const notice = container.querySelector(
      "[data-testid='transcripts-message-search-indexing']",
    );
    expect(notice?.textContent).toContain("more messages than one search ranks");
    const empty = container.querySelector("[data-testid='transcripts-message-search-empty']");
    expect(empty?.textContent).toContain("add a word to narrow it");
    expect(empty?.textContent).not.toContain("No messages match");
  });
});

describe("cross-session search — matched sessions", () => {
  it("counts the sessions that matched, not the root plus subagents", async () => {
    // Two subagent sessions matched and the root did not: "count - 1" said
    // "+1 subagent run".
    await searchWith({
      hits: [makeHit({ session_count: 2 })],
      next_cursor: null,
      body_scan: "complete",
      total: 1,
    });
    const label = container.querySelector("[data-testid='search-hit-sessions']");
    expect(label?.textContent).toBe("matches in 2 sessions");
  });

  it("shows no session count for a single matched session", async () => {
    await searchWith({
      hits: [makeHit({ session_count: 1 })],
      next_cursor: null,
      body_scan: "complete",
      total: 1,
    });
    expect(container.querySelector("[data-testid='search-hit-sessions']")).toBeNull();
  });
});

describe("cross-session search — timed-out query", () => {
  it("flags partial results without a stale timeout figure", async () => {
    await searchWith({ hits: [makeHit()], next_cursor: null, body_scan: "timed_out" });

    const notice = partialNotice();
    expect(notice).not.toBeNull();
    expect(notice?.textContent).toContain("The search timed out");
    expect(notice?.textContent).toContain("Add more specific words");
    // The copy used to promise "8 seconds"; the budget is the backend's call.
    expect(notice?.textContent).not.toMatch(/\d+ ?s(econds)?\b/);
    expect(notice?.className).toContain("bg-surface-warning");
    expect(notice?.className).not.toContain("destructive");

    const hit = container.querySelector("[data-testid='transcripts-message-search-hit']");
    expect(
      notice!.compareDocumentPosition(hit!) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(countText()).toContain("(partial)");
  });

  it("never claims there are no matches when the query timed out", async () => {
    await searchWith({ hits: [], next_cursor: null, body_scan: "timed_out" });

    expect(partialNotice()).not.toBeNull();
    const empty = container.querySelector("[data-testid='transcripts-message-search-empty']");
    expect(empty?.textContent).toContain("before the search timed out");
    expect(empty?.textContent).not.toContain("No messages match");
  });

  it("retries a timed-out first page with one request, not two", async () => {
    await searchWith({
      hits: [makeHit()],
      next_cursor: "cursor-page-2",
      body_scan: "timed_out",
    });

    await click(container.querySelector("[data-testid='transcripts-message-search-retry']"));

    // The hook is bound to page 1 already: its own mutate is the only fetch.
    // Revalidating the same key by name as well ran the search twice.
    expect(searchMutate).toHaveBeenCalledTimes(1);
    expect(searchMutate).toHaveBeenCalledWith(undefined, { revalidate: true });
    expect(globalMutate).not.toHaveBeenCalled();
  });

  it("retries from a later page against the first page, by key", async () => {
    mockMessageSearchResolver = (opts: UseTelemetryMessageSearchOptions) =>
      opts.cursor === "cursor-page-2"
        ? { hits: [], next_cursor: null, body_scan: "timed_out" }
        : { hits: [makeHit()], next_cursor: "cursor-page-2", body_scan: "complete", total: 2 };
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");
    const loadMore = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Load more"),
    );
    await click(loadMore ?? null);

    await click(container.querySelector("[data-testid='transcripts-message-search-retry']"));

    // The bound mutate belongs to page 2, which is being left: page 1 is
    // invalidated by name (nothing renders it yet, so this fetches nothing
    // itself) and the re-key to page 1 fetches it once.
    expect(globalMutate).toHaveBeenCalledTimes(1);
    const [key, data, opts] = globalMutate.mock.calls[0] as [string, unknown, unknown];
    // Page 1 of the unfiltered team search: the bare key.
    expect(key).toBe("/api/proxy/telemetry/sessions/search?q=inspect&limit=30");
    expect(data).toBeUndefined();
    expect(opts).toEqual({ revalidate: true });
    expect(searchMutate).not.toHaveBeenCalled();
    expect(messageSearchCalls.at(-1)?.cursor).toBeUndefined();
  });
});

describe("cross-session search — paging", () => {
  it("accumulates pages and counts the backend's total", async () => {
    mockMessageSearchResolver = (opts: UseTelemetryMessageSearchOptions) =>
      opts.cursor === "cursor-page-2"
        ? {
            hits: [makeHit({ family_root_session_id: "s3", session: { ...makeHit().session, id: "s3" } })],
            next_cursor: null,
            body_scan: "complete",
            total: 0,
          }
        : {
            hits: [
              makeHit(),
              makeHit({ family_root_session_id: "s2", session: { ...makeHit().session, id: "s2" } }),
            ],
            next_cursor: "cursor-page-2",
            body_scan: "complete",
            total: 3,
          };
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");
    expect(countText()).toBe("3 sessions");

    const loadMore = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Load more"),
    );
    await click(loadMore ?? null);

    expect(
      container.querySelectorAll("[data-testid='transcripts-message-search-hit']"),
    ).toHaveLength(3);
    expect(countText()).toBe("3 sessions");
  });
});

describe("cross-session search — page overlap", () => {
  it("shows a family that slid across the page boundary once", async () => {
    const s2 = makeHit({ family_root_session_id: "s2", session: { ...makeHit().session, id: "s2" } });
    const s3 = makeHit({ family_root_session_id: "s3", session: { ...makeHit().session, id: "s3" } });
    mockMessageSearchResolver = (opts: UseTelemetryMessageSearchOptions) =>
      opts.cursor === "cursor-page-2"
        ? { hits: [s2, s3], next_cursor: null, body_scan: "complete", total: 3 }
        : { hits: [makeHit(), s2], next_cursor: "cursor-page-2", body_scan: "complete", total: 3 };
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");
    const loadMore = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Load more"),
    );
    await click(loadMore ?? null);

    const titles = Array.from(
      container.querySelectorAll("[data-testid='transcripts-message-search-hit']"),
    );
    expect(titles).toHaveLength(3);
  });

  it("keys matches by unit, so two units of one event both render", async () => {
    const base = makeHit().matches![0];
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    await searchWith({
      hits: [
        makeHit({
          matches: [
            { ...base, unit_index: 0, speaker: "reasoning", snippet: "thinking about inspect" },
            { ...base, unit_index: 1, speaker: "assistant", snippet: "inspect done" },
          ],
        }),
      ],
      next_cursor: null,
      body_scan: "complete",
    });
    const matches = container.querySelectorAll("[data-testid='search-hit-match']");
    expect(matches).toHaveLength(2);
    const duplicateKey = consoleError.mock.calls.some((args) =>
      args.some((arg) => typeof arg === "string" && arg.includes("same key")),
    );
    consoleError.mockRestore();
    expect(duplicateKey).toBe(false);
  });
});

describe("cross-session search — facets and the list underneath", () => {
  async function clearSearch(): Promise<void> {
    await typeMessageSearch("");
  }

  it("keeps the list's default window when another facet changes mid-search", async () => {
    await mount(<TranscriptsPage />);
    const listSince = sessionsCalls[sessionsCalls.length - 1].since;
    expect(listSince).toBeDefined();
    await typeMessageSearch("inspect");
    // Search runs all time; changing the tool must not adopt that.
    await click(container.querySelector("[data-testid='session-facet-tool-codex']"));
    expect(messageSearchCalls[messageSearchCalls.length - 1].since).toBeUndefined();
    await clearSearch();

    const last = sessionsCalls[sessionsCalls.length - 1];
    expect(last.tool).toBe("codex");
    expect(last.since).toBe(listSince);
  });

  it("drops a search-only Speaker filter from the list's narrowing", async () => {
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");
    await click(container.querySelector("[data-testid='session-facet-speaker-human']"));
    expect(messageSearchCalls[messageSearchCalls.length - 1].speakers).toEqual(["human"]);
    await clearSearch();

    // Only the default window narrows the (empty) list: it is blamed, not
    // an invisible Speaker filter.
    const empty = container.querySelector("[data-testid='transcripts-filtered-empty']");
    expect(empty?.getAttribute("data-window-only")).toBe("true");
    expect(
      container.querySelector("[data-testid='session-facets-mobile-toggle']")?.textContent,
    ).toBe("Filters (0)");
  });

  it("counts repos for the selected teammate", async () => {
    await mount(<TranscriptsPage />);
    expect(reposCalls[reposCalls.length - 1].userId).toBeUndefined();
    const jordan = Array.from(
      container.querySelectorAll("[data-testid='session-facet-person-member']"),
    ).find((el) => el.textContent === "Jordan");
    await click(jordan ?? null);
    expect(reposCalls[reposCalls.length - 1]).toEqual({ scope: "team", userId: "user-2" });

    await click(container.querySelector("[data-testid='transcripts-scope-mine']"));
    expect(reposCalls[reposCalls.length - 1]).toEqual({ scope: "mine", userId: undefined });
  });
});

describe("cross-session search — complete / skipped / unavailable", () => {
  it("renders no partial chrome for a complete scan", async () => {
    await searchWith({ hits: [makeHit()], next_cursor: null, body_scan: "complete" });

    expect(partialNotice()).toBeNull();
    expect(countText()).not.toContain("(partial)");
  });

  it("says a stop-word query is too common rather than empty", async () => {
    await searchWith({ hits: [], next_cursor: null, body_scan: "skipped" });

    expect(partialNotice()).toBeNull();
    expect(
      container.querySelector("[data-testid='transcripts-message-search-empty']")?.textContent,
    ).toContain("too common to search");
  });

  it("says when the backend has no session-text index", async () => {
    await searchWith({ hits: [], next_cursor: null, body_scan: "unavailable" });

    expect(
      container.querySelector("[data-testid='transcripts-message-search-empty']")?.textContent,
    ).toContain("not available on this server");
  });

  it("searches all time by default and names the filters once narrowed", async () => {
    await searchWith({ hits: [], next_cursor: null, body_scan: "complete" });

    // The landing's 30-day list window is not a search window: the rail
    // shows All, and the query carries no lower bound.
    expect(messageSearchCalls[messageSearchCalls.length - 1].since).toBeUndefined();
    expect(
      container
        .querySelector("[data-testid='session-facet-date-all']")
        ?.getAttribute("aria-checked"),
    ).toBe("true");
    const empty = () =>
      container.querySelector("[data-testid='transcripts-message-search-empty']")?.textContent;
    expect(empty()).toBe("No messages match “inspect”.");

    await click(container.querySelector("[data-testid='session-facet-date-7']"));
    expect(messageSearchCalls[messageSearchCalls.length - 1].since).toBeDefined();
    expect(empty()).toContain("with these filters");
  });
});

describe("cross-session search — in-flight and failed states", () => {
  /**
   * The twin of the sessions-list assertion in `recent-sessions.test.tsx`.
   * This panel has its own `ErrorState`, and it carried the same `break-all`
   * that split an upstream message mid-word; a fix applied to one copy and
   * not the other is the failure mode worth a test.
   */
  it("wraps a failed search message at word boundaries and keeps it recoverable", async () => {
    const message =
      "statement timeout exceeded while scanning telemetry_event bodies";
    mockMessageSearchResult = {
      data: undefined,
      error: { status: 500, message } as TelemetryApiError,
      isLoading: false,
      mutate: searchMutate,
    };
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");

    expect(container.textContent).toContain("Search failed");
    const errorMessage = Array.from(container.querySelectorAll("p")).find(
      (p) => p.textContent === message,
    );
    expect(errorMessage).toBeTruthy();
    expect(errorMessage?.className).toContain("line-clamp-1");
    expect(errorMessage?.className).toContain("break-words");
    expect(errorMessage?.className).not.toContain("break-all");
    // Clamping only costs information if the remainder goes nowhere.
    expect(errorMessage?.getAttribute("title")).toBe(message);
  });

  it("offers a Retry when the first page fails", async () => {
    mockMessageSearchResult = {
      data: undefined,
      error: { status: 503, message: "telemetry unavailable" } as TelemetryApiError,
      isLoading: false,
      mutate: searchMutate,
    };
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");

    await click(
      container.querySelector("[data-testid='transcripts-message-search-error-retry']"),
    );
    expect(searchMutate).toHaveBeenCalledTimes(1);
  });

  it("keeps the loaded families when a later page fails, with an inline Retry", async () => {
    const s2 = makeHit({ family_root_session_id: "s2", session: { ...makeHit().session, id: "s2" } });
    mockMessageSearchStateResolver = (opts: UseTelemetryMessageSearchOptions) =>
      opts.cursor === "cursor-page-2"
        ? {
            data: undefined,
            error: { status: 502, message: "upstream reset" } as TelemetryApiError,
            isLoading: false,
          }
        : {
            data: { hits: [makeHit(), s2], next_cursor: "cursor-page-2", body_scan: "complete", total: 3 },
            isLoading: false,
          };
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");
    const loadMore = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Load more"),
    );
    await click(loadMore ?? null);

    // The page-1 families stay; no full-panel "Search failed".
    expect(
      container.querySelectorAll("[data-testid='transcripts-message-search-hit']"),
    ).toHaveLength(2);
    expect(container.textContent).not.toContain("Search failed");
    const pageError = container.querySelector(
      "[data-testid='transcripts-message-search-page-error']",
    );
    expect(pageError?.textContent).toContain("upstream reset");

    await click(
      container.querySelector("[data-testid='transcripts-message-search-page-retry']"),
    );
    // Re-fetches the failed page (the hook is bound to it), keeping page 1.
    expect(searchMutate).toHaveBeenCalledWith(undefined, { revalidate: true });
    expect(globalMutate).not.toHaveBeenCalled();
    expect(messageSearchCalls.at(-1)?.cursor).toBe("cursor-page-2");
  });

  it("shows a disabled Loading button while the next page is in flight", async () => {
    mockMessageSearchStateResolver = (opts: UseTelemetryMessageSearchOptions) =>
      opts.cursor === "cursor-page-2"
        ? { data: undefined, isLoading: true }
        : {
            data: { hits: [makeHit()], next_cursor: "cursor-page-2", body_scan: "complete", total: 2 },
            isLoading: false,
          };
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");
    const loadMore = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Load more"),
    );
    await click(loadMore ?? null);

    expect(
      container.querySelectorAll("[data-testid='transcripts-message-search-hit']"),
    ).toHaveLength(1);
    const loading = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Loading"),
    );
    expect(loading?.hasAttribute("disabled")).toBe(true);
  });

  it("shows card-shaped placeholders while the search is in flight", async () => {
    mockMessageSearchResult = {
      data: undefined,
      error: undefined,
      isLoading: true,
      mutate: searchMutate,
    };
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");

    // Four stubs, five bars each: badge + owner + repo, title, matches.
    expect(container.querySelectorAll(".animate-pulse")).toHaveLength(20);
  });
});

describe("repo grid — error retry", () => {
  it("offers a Retry that refetches the repo list", async () => {
    mockReposResult = {
      data: undefined,
      error: { status: 500, message: "boom" } as TelemetryApiError,
      isLoading: false,
      mutate: reposMutate,
    };
    await mount(<TranscriptsPage />);

    expect(container.textContent).toContain("Failed to load repos");
    await click(
      container.querySelector("[data-testid='transcripts-repos-error-retry']"),
    );
    expect(reposMutate).toHaveBeenCalledTimes(1);
  });

  it("keeps the 404 rollout state free of a retry button", async () => {
    mockReposResult = {
      data: undefined,
      error: { status: 404, message: "not found" } as TelemetryApiError,
      isLoading: false,
      mutate: reposMutate,
    };
    await mount(<TranscriptsPage />);

    expect(container.textContent).toContain("Repo grouping is rolling out");
    expect(
      container.querySelector("[data-testid='transcripts-repos-error-retry']"),
    ).toBeNull();
  });
});

describe("cross-session search — the search window", () => {
  function lastSearch(): UseTelemetryMessageSearchOptions {
    return messageSearchCalls[messageSearchCalls.length - 1];
  }

  it("Clear filters forgets a picked window, so search is all time again", async () => {
    await mount(<TranscriptsPage />);
    await click(container.querySelector("[data-testid='session-facet-date-7']"));
    // The (empty) list now blames the filters; clearing them resets everything.
    await click(container.querySelector("[data-testid='transcripts-clear-filters']"));
    await typeMessageSearch("inspect");

    expect(lastSearch().since).toBeUndefined();
    expect(
      container
        .querySelector("[data-testid='session-facet-date-all']")
        ?.getAttribute("aria-checked"),
    ).toBe("true");
  });

  it("re-clicking the active 30-day pill is not a window choice", async () => {
    await mount(<TranscriptsPage />);
    await click(container.querySelector("[data-testid='session-facet-date-30']"));
    await typeMessageSearch("inspect");

    expect(lastSearch().since).toBeUndefined();
  });

  it("a window picked on the list carries into the search", async () => {
    await mount(<TranscriptsPage />);
    await click(container.querySelector("[data-testid='session-facet-date-7']"));
    await typeMessageSearch("inspect");

    expect(lastSearch().since).toBeDefined();
  });

  it("typing a query alone counts no filters", async () => {
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");

    expect(
      container.querySelector("[data-testid='session-facets-mobile-toggle']")?.textContent,
    ).toBe("Filters (0)");
  });

  it("list-only toggles neither count nor narrow a search", async () => {
    mockMessageSearchResult = {
      data: { hits: [], next_cursor: null, body_scan: "complete" },
      error: undefined,
      isLoading: false,
      mutate: searchMutate,
    };
    await mount(<TranscriptsPage />);
    await click(container.querySelector("[data-testid='session-facet-has-errors']"));
    await click(container.querySelector("[data-testid='session-facet-show-orphans']"));
    await typeMessageSearch("inspect");

    expect(
      container.querySelector("[data-testid='session-facets-mobile-toggle']")?.textContent,
    ).toBe("Filters (0)");
    expect(
      container.querySelector("[data-testid='transcripts-message-search-empty']")?.textContent,
    ).toBe("No messages match “inspect”.");
  });
});

describe("cross-session search — paging resets on a facet change", () => {
  it("drops accumulated pages and the cursor when a facet changes", async () => {
    const s2 = makeHit({ family_root_session_id: "s2", session: { ...makeHit().session, id: "s2" } });
    const s3 = makeHit({ family_root_session_id: "s3", session: { ...makeHit().session, id: "s3" } });
    const codex = makeHit({
      family_root_session_id: "c1",
      session: { ...makeHit().session, id: "c1", tool: "codex" },
    });
    mockMessageSearchResolver = (opts: UseTelemetryMessageSearchOptions) => {
      if (opts.tool === "codex") {
        return { hits: [codex], next_cursor: null, body_scan: "complete", total: 1 };
      }
      return opts.cursor === "cursor-page-2"
        ? { hits: [s3], next_cursor: null, body_scan: "complete", total: 3 }
        : { hits: [makeHit(), s2], next_cursor: "cursor-page-2", body_scan: "complete", total: 3 };
    };
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");
    const loadMore = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Load more"),
    );
    await click(loadMore ?? null);
    expect(
      container.querySelectorAll("[data-testid='transcripts-message-search-hit']"),
    ).toHaveLength(3);

    await click(container.querySelector("[data-testid='session-facet-tool-codex']"));

    const last = messageSearchCalls[messageSearchCalls.length - 1];
    expect(last.tool).toBe("codex");
    expect(last.cursor).toBeUndefined();
    expect(
      container.querySelectorAll("[data-testid='transcripts-message-search-hit']"),
    ).toHaveLength(1);
  });
});

describe("/transcripts — teammate lookup failure", () => {
  it("shows a retryable notice in the Person facet instead of a one-person team", async () => {
    mockTeamResult = {
      data: undefined,
      error: { status: 503, message: "Team members are unavailable" } as TelemetryApiError,
      isLoading: false,
      mutate: teamMutate,
    };
    await mount(<TranscriptsPage />);

    expect(
      container.querySelector("[data-testid='session-facet-person-error']")?.textContent,
    ).toContain("Failed to load teammates.");
    expect(container.querySelectorAll("[data-testid='session-facet-person-member']")).toHaveLength(
      0,
    );
    await click(container.querySelector("[data-testid='session-facet-person-retry']"));
    expect(teamMutate).toHaveBeenCalledTimes(1);
  });

  it("renders no notice when the lookup succeeds", async () => {
    await mount(<TranscriptsPage />);
    expect(container.querySelector("[data-testid='session-facet-person-error']")).toBeNull();
  });
});
