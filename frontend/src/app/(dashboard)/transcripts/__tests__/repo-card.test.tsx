/**
 * Repo-facet rendering tests.
 *
 * These were the `RepoCard` / landing-grid tests (commit 964f3e9). Project 031
 * replaced the repo grid with a facet rail, so every case here is the
 * like-for-like successor of the card case it came from — same claim, new
 * markup:
 *   - matched   → canonical identity on the row: bare label, full `owner/repo`
 *                 in `title` and the accessible name. The card's GitHub link
 *                 did *not* survive the move — a navigation action inside a
 *                 filter control fires a different verb than every other row
 *                 and eats the label's width, so repo → GitHub now lives only
 *                 in the repo page header.
 *   - unmatched → bare derived key under "Not linked", with the new tooltip
 *   - ambiguous → "ambiguous" marker, owner hidden
 *   - __none__  → rendered as "Unattributed" inside the same group
 * plus the session count, which the card carried and the facet still does.
 *
 * `SessionFacets` is private to the page's composition, so we exercise it
 * through the exported `TranscriptsPage`, feeding rows in via a mocked
 * `useTelemetryRepos` — the same seam the card tests used.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import {
  UNATTRIBUTED_REPO_KEY,
  type TelemetryRepo,
  type TelemetryReposResponse,
  type TelemetryApiError,
} from "@/lib/api/telemetry";

// ---------- Mocks ----------

// The SWR hooks are the single seam between the page and the network; we
// swap them for value-returning stubs so the rail renders synchronously.
let mockReposResult: {
  data?: TelemetryReposResponse;
  error?: TelemetryApiError;
  isLoading: boolean;
};

let mockMessageSearchResult: {
  data?: import("@/lib/api/telemetry").SessionMessageSearchResponse;
  error?: TelemetryApiError;
  isLoading: boolean;
};

vi.mock("@/lib/api/telemetry", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/telemetry")>();
  return {
    ...actual,
    useTelemetryRepos: () => mockReposResult,
    useTelemetrySessionCount: () => ({ data: { count: 0 }, error: undefined, isLoading: false }),
    useTelemetryTeam: () => ({ data: { members: [] }, error: undefined, isLoading: false }),
    useTelemetryMessageSearch: () => mockMessageSearchResult,
    // The landing body is now the sessions list; it must not reach the network.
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

// next/link is awkward to render in happy-dom without a router; the real
// component only uses it for navigation, which these tests don't drive.
vi.mock("next/link", () => ({
  default: ({
    children,
    ...rest
  }: { children: React.ReactNode } & Record<string, unknown>) => (
    <a {...(rest as Record<string, string>)}>{children}</a>
  ),
}));

// TranscriptsTabs (rendered by the page) calls usePathname.
vi.mock("next/navigation", () => ({
  usePathname: () => "/transcripts",
}));

vi.mock("@/components/ui/scroll-area", () => ({
  ScrollArea: ({ children, className }: { children: React.ReactNode; className?: string }) => (
    <div className={className}>{children}</div>
  ),
}));

import TranscriptsPage from "../page";

// ---------- Helpers ----------

function makeRepo(overrides: Partial<TelemetryRepo>): TelemetryRepo {
  return {
    repo_key: "acme/widget",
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

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

beforeEach(() => {
  mockReposResult = { data: undefined, error: undefined, isLoading: false };
  mockMessageSearchResult = { data: undefined, error: undefined, isLoading: false };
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

function renderWithRepos(repos: TelemetryRepo[]): Promise<void> {
  mockReposResult = {
    data: { repos },
    error: undefined,
    isLoading: false,
  };
  return mount(<TranscriptsPage />);
}

/** Every selectable repo facet row, in render order. */
function repoRows(): HTMLElement[] {
  return Array.from(
    container.querySelectorAll("[data-testid='session-facet-repo']"),
  );
}

function repoRow(repoKey: string): HTMLElement | null {
  return container.querySelector(
    `[data-testid='session-facet-repo'][data-repo-key='${repoKey}']`,
  );
}

/**
 * Any GitHub link inside the rail. The card had one per repo; the facet has
 * none, so every case asserts this is null. Scoped to the rail because the
 * empty session list also links to github.com (the install doc), and that
 * link is not what any of these cases is about.
 */
function githubLink(): HTMLAnchorElement | null {
  return container.querySelector(
    "[data-testid='session-facets'] a[href^='https://github.com/']",
  ) as HTMLAnchorElement | null;
}

function notLinkedGroup(): HTMLDetailsElement | null {
  return container.querySelector(
    "[data-testid='session-facet-not-linked']",
  ) as HTMLDetailsElement | null;
}

/** The marker element a not-linked row carries, if any. */
function markerFor(repoKey: string): HTMLElement | null {
  return repoRow(repoKey)?.querySelector("[title]") ?? null;
}

// ---------- Tests ----------

describe("repo facet — matched", () => {
  it("renders the canonical identity and no navigation affordance", async () => {
    await renderWithRepos([
      makeRepo({
        repo_key: "neura",
        repo_full_name: "abhirupghosh/neura",
        repo_owner: "abhirupghosh",
        matched: true,
        ambiguous: false,
      }),
    ]);

    // The visible label is the bare name: a 240px rail truncated every repo
    // in one org to the same "abhirupghosh/sai…" prefix, which made the rail
    // unusable for picking a repo. The full identity is still reachable — as
    // the hover title and, more importantly, the accessible name.
    const row = repoRow("neura");
    expect(row).not.toBeNull();
    expect(row?.textContent).toContain("neura");
    expect(row?.getAttribute("title")).toBe("abhirupghosh/neura");
    expect(row?.getAttribute("aria-label")).toBe(
      "abhirupghosh/neura",
    );
    // No second repo shares the bare name, so the owner line stays off.
    expect(
      row?.querySelector("[data-testid='session-facet-repo-owner']"),
    ).toBeNull();

    // The card's per-repo GitHub link did not come along: the row is a filter,
    // and a second, differently-verbed target inside it cost ~20px of the
    // label's width for an action the repo page header already offers.
    expect(githubLink()).toBeNull();

    // A linked repo is never filed under "Not linked".
    expect(notLinkedGroup()).toBeNull();
    expect(container.textContent).not.toContain("ambiguous");
  });

  it("renders the full name when repo_full_name has no slash", async () => {
    // Defensive: the card used to strip the owner segment and fall back to the
    // whole name; the facet renders the full name directly, so a single-segment
    // name must still come out intact rather than empty.
    await renderWithRepos([
      makeRepo({
        repo_key: "lonely",
        repo_full_name: "lonely",
        repo_owner: "lonely",
        matched: true,
      }),
    ]);
    expect(repoRow("lonely")?.textContent).toContain("lonely");
  });

  it("shows the session count on the repo facet", async () => {
    // The count was on the card; it survives as the right-hand number on the
    // facet row. `/repos` is unfiltered, so this is the only facet that gets
    // to show one.
    await renderWithRepos([
      makeRepo({
        repo_key: "neura",
        repo_full_name: "abhirupghosh/neura",
        repo_owner: "abhirupghosh",
        matched: true,
        session_count: 42,
      }),
    ]);
    expect(repoRow("neura")?.textContent).toContain("42");
  });
});

describe("repo facet — unmatched", () => {
  it("files the bare derived key under a collapsed 'Not linked (N)' group", async () => {
    await renderWithRepos([
      makeRepo({
        repo_key: "acme/internal-tool",
        repo_full_name: null,
        repo_owner: null,
        matched: false,
        ambiguous: false,
      }),
    ]);

    const group = notLinkedGroup();
    expect(group).not.toBeNull();
    // Collapsed by default — unresolvable keys are the long tail, not the lede.
    expect(group?.open).toBeFalsy();
    // The summary is shaped like the facet rows above it: label on the left,
    // count in its own fixed column — not a parenthesised caption — and in
    // the same unit those rows use, sessions.
    const summary = group?.querySelector("summary");
    expect(summary?.textContent).toContain("Not linked");
    expect(
      summary?.querySelector("[data-testid='session-facet-not-linked-count']")
        ?.textContent,
    ).toBe("3");

    // The row label is the raw derived key, untouched.
    expect(repoRow("acme/internal-tool")?.textContent).toContain(
      "acme/internal-tool",
    );
    // "UNMATCHED" is gone; the copy now says what the reader can't do.
    expect(container.textContent).not.toContain("unmatched");
    expect(markerFor("acme/internal-tool")?.textContent).toBe("Not linked");
    expect(markerFor("acme/internal-tool")?.getAttribute("title")).toBe(
      "This folder name didn't resolve to a linked GitHub repository.",
    );
    expect(container.textContent).not.toContain("ambiguous");
    expect(githubLink()).toBeNull();
  });

  it("treats matched-without-a-full-name as not linked", async () => {
    // matched without a full name is not trustworthy as canonical, so the row
    // must fall back to the not-linked treatment (no link).
    await renderWithRepos([
      makeRepo({
        repo_key: "acme/half-matched",
        repo_full_name: null,
        repo_owner: "acme",
        matched: true,
        ambiguous: false,
      }),
    ]);
    expect(repoRow("acme/half-matched")?.textContent).toContain(
      "acme/half-matched",
    );
    expect(markerFor("acme/half-matched")?.textContent).toBe("Not linked");
    expect(githubLink()).toBeNull();
  });
});

describe("repo facet — ambiguous", () => {
  it("keeps its own marker and tooltip, shows no GitHub link, hides the owner", async () => {
    await renderWithRepos([
      makeRepo({
        repo_key: "widget",
        // Even with a full name present, ambiguous must suppress canonical.
        repo_full_name: "acme/widget",
        repo_owner: "acme",
        matched: true,
        ambiguous: true,
      }),
    ]);

    expect(markerFor("widget")?.textContent).toBe("ambiguous");
    expect(markerFor("widget")?.getAttribute("title")).toBe(
      "This key matched more than one repo; pick the right one to link it.",
    );
    expect(container.textContent).not.toContain("unmatched");
    expect(githubLink()).toBeNull();
    // Label falls back to the bare derived key; the canonical owner prefix is
    // not shown for ambiguous matches.
    expect(repoRow("widget")?.textContent).toContain("widget");
    expect(container.textContent).not.toContain("acme/");
  });
});

describe("repo facet — unattributed", () => {
  it("renders the __none__ key as 'Unattributed' inside the not-linked group", async () => {
    await renderWithRepos([
      makeRepo({
        repo_key: UNATTRIBUTED_REPO_KEY,
        session_count: 5,
        matched: false,
        ambiguous: false,
      }),
    ]);

    const row = repoRow(UNATTRIBUTED_REPO_KEY);
    expect(row).not.toBeNull();
    expect(row?.textContent).toContain("Unattributed");
    expect(row?.textContent).toContain("5");
    // It lives under the same disclosure as the unresolvable keys…
    expect(notLinkedGroup()?.contains(row!)).toBe(true);
    // …but the sentinel key itself is never shown to the reader.
    expect(container.textContent).not.toContain(UNATTRIBUTED_REPO_KEY);
    // "Not linked" is about a folder that failed to resolve; the absence of a
    // repo is a different thing and carries no marker.
    expect(markerFor(UNATTRIBUTED_REPO_KEY)).toBeNull();
  });

  it("sorts the unattributed bucket last among the not-linked keys", async () => {
    await renderWithRepos([
      makeRepo({ repo_key: UNATTRIBUTED_REPO_KEY, session_count: 5 }),
      makeRepo({ repo_key: "acme/internal-tool" }),
    ]);
    const keys = repoRows().map((r) => r.getAttribute("data-repo-key"));
    expect(keys.indexOf("acme/internal-tool")).toBeLessThan(
      keys.indexOf(UNATTRIBUTED_REPO_KEY),
    );
  });
});

describe("repo facet — ordering", () => {
  it("lists linked repos before the not-linked disclosure", async () => {
    await renderWithRepos([
      makeRepo({ repo_key: "acme/internal-tool" }),
      makeRepo({
        repo_key: "neura",
        repo_full_name: "abhirupghosh/neura",
        repo_owner: "abhirupghosh",
        matched: true,
      }),
    ]);
    const linkedRow = repoRow("neura")!;
    const unlinkedRow = repoRow("acme/internal-tool")!;
    expect(
      linkedRow.compareDocumentPosition(unlinkedRow) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });
});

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
  // Past the page's search debounce (SEARCH_DEBOUNCE_MS = 450 in page.tsx).
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 500));
  });
}

describe("cross-session message search", () => {
  it("renders the search field on the landing page", async () => {
    await renderWithRepos([makeRepo({ repo_key: "neura" })]);
    const input = container.querySelector(
      "[data-testid='transcripts-message-search']",
    ) as HTMLInputElement | null;
    expect(input).toBeTruthy();
    expect(input?.getAttribute("aria-label")).toBe("Search sessions and messages…");
    expect(input?.getAttribute("placeholder")).toBe("Search the team's sessions…");
  });

  it("replaces the session list with message hits", async () => {
    mockMessageSearchResult = {
      data: {
        hits: [
          {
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
            match_count: 2,
            hostname: "dev-mbp",
          },
        ],
        next_cursor: null,
      },
      error: undefined,
      isLoading: false,
    };
    await renderWithRepos([makeRepo({ repo_key: "neura" })]);

    await typeMessageSearch("inspect");

    const hit = container.querySelector(
      "[data-testid='transcripts-message-search-hit']",
    );
    expect(hit?.textContent).toContain("please inspect this payload");
    expect(hit?.textContent).toContain("dev-mbp");
    expect(container.querySelector("mark")?.textContent).toBe("inspect");
    expect(
      hit?.querySelector("[data-testid='search-hit-title']")?.getAttribute("href"),
    ).toBe("/transcripts/s1?q=inspect");
    expect(
      hit?.querySelector("[data-testid='search-hit-match']")?.getAttribute("href"),
    ).toBe("/transcripts/s1?seq=3&q=inspect");

    // The rail stays on screen so the page does not reflow between list mode
    // and search mode — and it keeps filtering: the repo facet applies to the
    // search too.
    expect(repoRow("neura")).not.toBeNull();
    expect(repoRow("neura")?.hasAttribute("disabled")).toBe(false);
  });

  it("shows an empty state when no messages match", async () => {
    mockMessageSearchResult = {
      data: { hits: [], next_cursor: null },
      error: undefined,
      isLoading: false,
    };
    await renderWithRepos([makeRepo({ repo_key: "neura" })]);
    await typeMessageSearch("xyzzy");
    expect(
      container.querySelector("[data-testid='transcripts-message-search-empty']")
        ?.textContent,
    ).toContain("No messages match “xyzzy”.");
  });
});

describe("repo facet — labels and counts", () => {
  it("disambiguates two repos that share a bare name", async () => {
    // Same owner, same bare name is impossible; different owners is not, and
    // it is the only case where dropping the owner would make two rows read
    // identically. The owner comes back exactly then, and not otherwise.
    await renderWithRepos([
      makeRepo({
        repo_key: "widget-a",
        repo_full_name: "abhirupghosh/widget",
        repo_owner: "abhirupghosh",
        matched: true,
      }),
      makeRepo({
        repo_key: "widget-b",
        repo_full_name: "Acme/widget",
        repo_owner: "Acme",
        matched: true,
      }),
      makeRepo({
        repo_key: "solo",
        repo_full_name: "abhirupghosh/neura",
        repo_owner: "abhirupghosh",
        matched: true,
      }),
    ]);

    const ownerOf = (key: string) =>
      repoRow(key)?.querySelector(
        "[data-testid='session-facet-repo-owner']",
      )?.textContent;
    expect(ownerOf("widget-a")).toBe("abhirupghosh");
    expect(ownerOf("widget-b")).toBe("Acme");
    // The uncontested repo spends none of the rail's width on its owner.
    expect(ownerOf("solo")).toBeUndefined();

    // Whatever the label does, the accessible name is the full identity.
    expect(repoRow("widget-a")?.getAttribute("aria-label")).toBe(
      "abhirupghosh/widget",
    );
    expect(repoRow("widget-b")?.getAttribute("aria-label")).toBe("Acme/widget");
  });

  it("counts the rows the list will render, not every session ever", async () => {
    // The rail's number is read as a promise about the list one click away.
    // `session_count` includes agent runs the rolled-up list folds under
    // their parent, so it promised 342 above a list that renders 142.
    await renderWithRepos([
      makeRepo({
        repo_key: "neura",
        repo_full_name: "abhirupghosh/neura",
        repo_owner: "abhirupghosh",
        matched: true,
        session_count: 342,
        root_session_count: 142,
      }),
    ]);

    const count = repoRow("neura")?.querySelector(
      "[data-testid='session-facet-repo-count']",
    );
    expect(count?.textContent).toBe("142");
    // The folded remainder is disclosed rather than discarded, so the reader
    // who expected 342 gets the reconciliation instead of suspecting a bug.
    expect(count?.getAttribute("title")).toContain("200 agent runs");
  });

  it("falls back to session_count when the backend omits the root count", async () => {
    await renderWithRepos([
      makeRepo({
        repo_key: "neura",
        repo_full_name: "abhirupghosh/neura",
        repo_owner: "abhirupghosh",
        matched: true,
        session_count: 7,
      }),
    ]);

    const count = repoRow("neura")?.querySelector(
      "[data-testid='session-facet-repo-count']",
    );
    expect(count?.textContent).toBe("7");
    // Nothing to reconcile, so no hover copy inventing a breakdown.
    expect(count?.getAttribute("title")).toBeNull();
  });
});
