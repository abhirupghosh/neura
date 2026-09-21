/**
 * Partial-result honesty for the cross-session message search, plus the
 * repo-grid error retry.
 *
 * The backend bounds the event-body pass of `/telemetry/sessions/search`
 * with an 8s statement timeout and reports the outcome as
 * `body_scan: "complete" | "timed_out" | "skipped"`. When it timed out we
 * must never tell the user "no messages match" — we only know that
 * nothing matched in the slice we managed to scan.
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

let mockReposResult: {
  data?: TelemetryReposResponse;
  error?: TelemetryApiError;
  isLoading: boolean;
  mutate: typeof reposMutate;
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
    useTelemetryRepos: () => mockReposResult,
    useTelemetryMessageSearch: (
      _q: string,
      opts: UseTelemetryMessageSearchOptions = {},
    ) => {
      messageSearchCalls.push(opts);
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
    useTelemetrySessions: () => ({
      data: { sessions: [], next_cursor: null },
      error: undefined,
      isLoading: false,
      mutate: () => {},
    }),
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
    },
    event_id: "e1",
    seq: 3,
    event_type: "user_message",
    occurred_at: "2026-06-02T12:01:00Z",
    snippet: "please inspect this payload",
    match_count: 1,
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
  mockMessageSearchResolver = null;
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

/** Drive the debounced (250ms) search field so the hit list mounts. */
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
    await new Promise((resolve) => setTimeout(resolve, 300));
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

function daysSelect(): HTMLSelectElement | null {
  return container.querySelector(
    "[data-testid='transcripts-message-search-days']",
  );
}

/** Drive a native <select> the way React's onChange listener expects. */
async function selectDays(value: string): Promise<void> {
  const select = daysSelect();
  expect(select).toBeTruthy();
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(
      window.HTMLSelectElement.prototype,
      "value",
    )?.set;
    setter?.call(select, value);
    select?.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

function countText(): string | undefined {
  return (
    container.querySelector(
      "[data-testid='transcripts-message-search-count']",
    )?.textContent ?? undefined
  );
}

// ---------- Tests ----------

describe("cross-session search — timed-out body scan", () => {
  it("flags partial results above a populated hit list", async () => {
    await searchWith({
      hits: [makeHit()],
      next_cursor: null,
      body_scan: "timed_out",
    });

    const notice = partialNotice();
    expect(notice).not.toBeNull();
    expect(notice?.textContent).toContain("Results may be incomplete");
    expect(notice?.textContent).toContain("timed out after 8 seconds");
    // Narrow-your-search guidance travels with the notice.
    expect(notice?.textContent).toContain(
      "Add more words to your search to narrow it",
    );
    // Degradation, not failure: warning surface, never destructive.
    expect(notice?.className).toContain("bg-surface-warning");
    expect(notice?.className).not.toContain("destructive");

    // The notice precedes the hits it qualifies.
    const hit = container.querySelector(
      "[data-testid='transcripts-message-search-hit']",
    );
    expect(hit).not.toBeNull();
    expect(
      notice!.compareDocumentPosition(hit!) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    // The count line owns up to being a floor, not a total.
    expect(
      container.querySelector(
        "[data-testid='transcripts-message-search-count']",
      )?.textContent,
    ).toContain("(partial)");
  });

  it("never claims there are no matches when the scan was cut short", async () => {
    await searchWith({ hits: [], next_cursor: null, body_scan: "timed_out" });

    expect(partialNotice()).not.toBeNull();
    const empty = container.querySelector(
      "[data-testid='transcripts-message-search-empty']",
    );
    expect(empty?.textContent).toContain(
      "No matches in the part of the corpus we scanned",
    );
    expect(empty?.textContent).not.toContain("No messages match");
  });

  it("retries the search when Retry is clicked", async () => {
    await searchWith({
      hits: [makeHit()],
      next_cursor: null,
      body_scan: "timed_out",
    });

    await click(
      container.querySelector(
        "[data-testid='transcripts-message-search-retry']",
      ),
    );
    expect(searchMutate).toHaveBeenCalledTimes(1);
  });

  it("retries against the first page, bypassing the deduping window", async () => {
    // `partial` can be set by a page already folded into the accumulator, and
    // `mutate` follows the CURRENT cursor — so revalidating it can never
    // repair the earlier page. Retry has to reset to page 1 and revalidate
    // that key by name, with `revalidate: true` so the 8s dedupe does not
    // serve the same cached body back and clear the notice for free.
    await searchWith({
      hits: [makeHit()],
      next_cursor: "cursor-page-2",
      body_scan: "timed_out",
    });

    await click(
      container.querySelector(
        "[data-testid='transcripts-message-search-retry']",
      ),
    );

    expect(globalMutate).toHaveBeenCalledTimes(1);
    const [key, data, opts] = globalMutate.mock.calls[0] as [string, unknown, unknown];
    // Page 1 means no cursor in the key.
    expect(key).toContain("/api/proxy/telemetry/sessions/search?");
    expect(key).not.toContain("cursor=");
    expect(key).toContain("q=inspect");
    expect(data).toBeUndefined();
    expect(opts).toEqual({ revalidate: true });
  });
});

describe("cross-session search — narrowing the time window", () => {
  /**
   * Stand in for the real hook: page 1 and page 2 of the default (unpinned)
   * window, and a single narrower page once `days` is set.
   */
  function resolver(
    opts: UseTelemetryMessageSearchOptions,
  ): SessionMessageSearchResponse {
    if (opts.days === 7) {
      return {
        hits: [makeHit({ session: { ...makeHit().session, id: "narrow-1" } })],
        next_cursor: null,
        body_scan: "timed_out",
      };
    }
    if (opts.cursor === "cursor-page-2") {
      return {
        hits: [makeHit({ session: { ...makeHit().session, id: "s3" } })],
        next_cursor: null,
        body_scan: "timed_out",
      };
    }
    return {
      hits: [
        makeHit(),
        makeHit({ session: { ...makeHit().session, id: "s2" } }),
      ],
      next_cursor: "cursor-page-2",
      body_scan: "timed_out",
    };
  }

  /**
   * Same fixture, but the narrowed scan SUCCEEDS — which is the point of
   * narrowing, and the state the disclosure has to survive.
   */
  function narrowingSucceedsResolver(
    opts: UseTelemetryMessageSearchOptions,
  ): SessionMessageSearchResponse {
    if (opts.days === 7) {
      return {
        hits: [makeHit({ session: { ...makeHit().session, id: "narrow-1" } })],
        next_cursor: null,
        body_scan: "complete",
      };
    }
    return {
      hits: [makeHit(), makeHit({ session: { ...makeHit().session, id: "s2" } })],
      next_cursor: null,
      body_scan: "timed_out",
    };
  }

  it("offers the window control on a timed-out scan", async () => {
    await searchWith({
      hits: [makeHit()],
      next_cursor: null,
      body_scan: "timed_out",
    });

    const select = daysSelect();
    expect(select).not.toBeNull();
    expect(select?.getAttribute("aria-label")).toBe("Search window");
    // It never lies about the current scope: unset means the backend's 90.
    expect(select?.value).toBe("90");
    expect(
      Array.from(select!.querySelectorAll("option")).map((o) => o.value),
    ).toEqual(["7", "30", "90"]);
    // The notice names the new escape hatch alongside the old one.
    expect(partialNotice()?.textContent).toContain("narrow the time window");
  });

  it("keeps the window disclosure after the narrowed scan stops timing out", async () => {
    // The regression: narrowing is the CURE for the timeout, so gating the
    // disclosure on `partial` retired it at exactly the moment the results
    // became a clipped corpus presented as a complete one — with no control
    // left to widen and no mention of the window anywhere on the surface.
    mockMessageSearchResolver = narrowingSucceedsResolver;
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");
    expect(countText()).toContain("2 sessions");

    await selectDays("7");

    // The scan came back complete — no warning chrome…
    expect(countText()).not.toContain("(partial)");
    expect(
      container.querySelector("[data-testid='transcripts-message-search-retry']"),
    ).toBeNull();
    // …but the window is still pinned, still named, and still undoable.
    expect(partialNotice()?.getAttribute("data-partial")).toBe("false");
    expect(partialNotice()?.textContent).toContain("Searched the last 7 days");
    expect(daysSelect()?.value).toBe("7");
    expect(countText()).toContain("last 7 days");
  });

  it("widening back to the default unpins the window and retires the notice", async () => {
    mockMessageSearchResolver = narrowingSucceedsResolver;
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");
    await selectDays("7");
    expect(daysSelect()?.value).toBe("7");

    await selectDays("90");

    // Cleared, not pinned to 90: the key returns to the unnarrowed form the
    // backend's own default produces, and the count stops carrying a window.
    const last = messageSearchCalls[messageSearchCalls.length - 1];
    expect(last.days).toBeUndefined();
    expect(countText()).not.toContain("last 90 days");
  });

  it("re-keys the search with days= and drops the accumulated pages", async () => {
    mockMessageSearchResolver = resolver;
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");

    expect(countText()).toContain("2 sessions");

    // Accumulate a second page, then narrow.
    const loadMore = Array.from(container.querySelectorAll("button")).find(
      (b) => b.textContent?.includes("Load more"),
    );
    await click(loadMore ?? null);
    expect(countText()).toContain("3 sessions");

    await selectDays("7");

    // The hook is now bound to the narrowed, cursor-less key…
    const last = messageSearchCalls[messageSearchCalls.length - 1];
    expect(last.days).toBe(7);
    expect(last.cursor).toBeUndefined();
    // …and the 90-day hits are gone rather than glued above the 7-day ones.
    expect(countText()).toContain("1 session");
  });

  it("retries the NARROWED first page, not the default-window one", async () => {
    mockMessageSearchResolver = resolver;
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");
    await selectDays("7");
    globalMutate.mockReset();

    await click(
      container.querySelector(
        "[data-testid='transcripts-message-search-retry']",
      ),
    );

    expect(globalMutate).toHaveBeenCalledTimes(1);
    const [key] = globalMutate.mock.calls[0] as [string];
    expect(key).toContain("days=7");
    expect(key).not.toContain("cursor=");
  });

  it("keeps days off the query string until the reader narrows", async () => {
    await searchWith({
      hits: [makeHit()],
      next_cursor: null,
      body_scan: "timed_out",
    });

    // Retry on an unnarrowed search must rebuild today's exact page-1 key.
    await click(
      container.querySelector(
        "[data-testid='transcripts-message-search-retry']",
      ),
    );
    const [key] = globalMutate.mock.calls[0] as [string];
    expect(key).toBe(
      "/api/proxy/telemetry/sessions/search?q=inspect&limit=30",
    );
  });
});

describe("cross-session search — complete / skipped scans", () => {
  it("renders no partial chrome for a complete scan", async () => {
    await searchWith({
      hits: [makeHit()],
      next_cursor: null,
      body_scan: "complete",
    });

    expect(partialNotice()).toBeNull();
    expect(daysSelect()).toBeNull();
    expect(
      container.querySelector(
        "[data-testid='transcripts-message-search-count']",
      )?.textContent,
    ).not.toContain("(partial)");
  });

  it("renders no partial chrome for a skipped scan and keeps the old empty copy", async () => {
    await searchWith({ hits: [], next_cursor: null, body_scan: "skipped" });

    expect(partialNotice()).toBeNull();
    expect(daysSelect()).toBeNull();
    expect(
      container.querySelector(
        "[data-testid='transcripts-message-search-empty']",
      )?.textContent,
    ).toContain("No messages match");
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

  /**
   * jsdom has no layout, so this cannot measure the 86px the skeleton is
   * built to match. What it can pin is the silhouette that arithmetic rests
   * on: three lines, because `MessageSearchHitRow` is a three-line row. The
   * two-line `SessionRow` skeleton was copied in here once already.
   */
  it("stands in for a three-line hit row while the scan is in flight", async () => {
    mockMessageSearchResult = {
      data: undefined,
      error: undefined,
      isLoading: true,
      mutate: searchMutate,
    };
    await mount(<TranscriptsPage />);
    await typeMessageSearch("inspect");

    // Six stubs, five bars each: badge + badge + meta, snippet, timestamp.
    // Exact, not a threshold: the two-line copy scored 18 and would have
    // passed any `> 0` this assertion could have been written with.
    expect(container.querySelectorAll(".animate-pulse")).toHaveLength(30);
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
