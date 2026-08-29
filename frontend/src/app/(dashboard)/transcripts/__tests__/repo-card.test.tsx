/**
 * RepoCard / landing-grid rendering tests (commit 964f3e9).
 *
 * `RepoCard` is a private component inside `transcripts/page.tsx`, so we
 * exercise it through the exported `TranscriptsPage`, feeding the repo
 * rows in via a mocked `useTelemetryRepos`. This mirrors the real render
 * path (page → grid → RepoCard) without exporting internals.
 *
 * Covers the four canonical-identity branches the commit introduced:
 *   - matched   → canonical owner/repo + GitHub link (target/rel set)
 *   - unmatched → bare derived key + "unmatched" badge, no GitHub link
 *   - ambiguous → "ambiguous" badge, no GitHub link, owner hidden
 *   - __none__  → the Unattributed treatment still renders
 *
 * Harness mirrors the repo's existing component tests (createRoot + act,
 * with next/link and next/navigation mocked for happy-dom).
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

// The SWR hook is the single seam between the page and the network; we
// swap it for a value-returning stub so the grid renders synchronously.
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
    useTelemetryMessageSearch: () => mockMessageSearchResult,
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

function repoCard(): HTMLElement | null {
  return container.querySelector("[data-testid='transcripts-repo-card']");
}

function githubLink(): HTMLAnchorElement | null {
  return container.querySelector(
    "a[href^='https://github.com/']",
  ) as HTMLAnchorElement | null;
}

// ---------- Tests ----------

describe("RepoCard — matched", () => {
  it("renders canonical owner/repo and a GitHub link", async () => {
    await renderWithRepos([
      makeRepo({
        repo_key: "neura",
        repo_full_name: "abhirupghosh/neura",
        repo_owner: "abhirupghosh",
        matched: true,
        ambiguous: false,
      }),
    ]);

    // Canonical owner prefix + repo name (owner stripped from the title).
    expect(container.textContent).toContain("abhirupghosh/");
    const card = repoCard();
    expect(card?.textContent).toBe("neura");

    const link = githubLink();
    expect(link).not.toBeNull();
    expect(link?.getAttribute("href")).toBe(
      "https://github.com/abhirupghosh/neura",
    );
    expect(link?.getAttribute("target")).toBe("_blank");
    expect(link?.getAttribute("rel")).toBe("noopener noreferrer");

    // The matched branch must NOT render the fallback badges.
    expect(container.textContent).not.toContain("unmatched");
    expect(container.textContent).not.toContain("ambiguous");
  });

  it("renders the full name when repo_full_name has no slash to strip", async () => {
    // Defensive: a single-segment full name falls back to itself rather
    // than rendering empty after split/slice.
    await renderWithRepos([
      makeRepo({
        repo_key: "lonely",
        repo_full_name: "lonely",
        repo_owner: "lonely",
        matched: true,
      }),
    ]);
    expect(repoCard()?.textContent).toBe("lonely");
  });
});

describe("RepoCard — unmatched", () => {
  it("renders the bare derived key, an 'unmatched' badge, and no GitHub link", async () => {
    await renderWithRepos([
      makeRepo({
        repo_key: "acme/internal-tool",
        repo_full_name: null,
        repo_owner: null,
        matched: false,
        ambiguous: false,
      }),
    ]);

    // The card title is the raw derived key, untouched.
    expect(repoCard()?.textContent).toBe("acme/internal-tool");
    expect(container.textContent).toContain("unmatched");
    expect(container.textContent).not.toContain("ambiguous");
    expect(githubLink()).toBeNull();
  });

  it("renders unmatched when matched is true but repo_full_name is missing", async () => {
    // matched without a full name is not trustworthy as canonical, so the
    // card must fall back to the unmatched treatment (no link).
    await renderWithRepos([
      makeRepo({
        repo_key: "acme/half-matched",
        repo_full_name: null,
        repo_owner: "acme",
        matched: true,
        ambiguous: false,
      }),
    ]);
    expect(repoCard()?.textContent).toBe("acme/half-matched");
    expect(container.textContent).toContain("unmatched");
    expect(githubLink()).toBeNull();
  });
});

describe("RepoCard — ambiguous", () => {
  it("renders the 'ambiguous' badge, no GitHub link, and hides the owner", async () => {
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

    expect(container.textContent).toContain("ambiguous");
    expect(container.textContent).not.toContain("unmatched");
    expect(githubLink()).toBeNull();
    // Title falls back to the bare derived key; canonical owner prefix
    // is not shown for ambiguous matches.
    expect(repoCard()?.textContent).toBe("widget");
    expect(container.textContent).not.toContain("acme/");
  });
});

describe("RepoCard — unattributed", () => {
  it("renders the Unattributed treatment for the __none__ key", async () => {
    await renderWithRepos([
      makeRepo({
        repo_key: UNATTRIBUTED_REPO_KEY,
        session_count: 5,
        matched: false,
        ambiguous: false,
      }),
    ]);

    const unattributed = container.querySelector(
      "[data-testid='transcripts-unattributed-card']",
    );
    expect(unattributed).not.toBeNull();
    expect(container.textContent).toContain("Unattributed");
    expect(container.textContent).toContain("Unattributed sessions");
    // The unattributed bucket is split out of the repo grid, so it must
    // not render as a normal repo card.
    expect(repoCard()).toBeNull();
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
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 300));
  });
}

describe("cross-session message search", () => {
  it("renders the search field on the landing page", async () => {
    await renderWithRepos([makeRepo({ repo_key: "neura" })]);
    const input = container.querySelector(
      "[data-testid='transcripts-message-search']",
    ) as HTMLInputElement | null;
    expect(input).toBeTruthy();
    expect(input?.getAttribute("placeholder")).toBe("Search messages across sessions…");
  });

  it("replaces the repo grid with message hits", async () => {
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
    expect(repoCard()).toBeTruthy();

    await typeMessageSearch("inspect");

    expect(container.querySelector("[data-testid='transcripts-message-search-hit']")?.textContent).toContain(
      "please inspect this payload",
    );
    expect(container.querySelector("[data-testid='transcripts-message-search-hit']")?.textContent).toContain(
      "dev-mbp",
    );
    expect(container.querySelector("mark")?.textContent).toBe("inspect");
    expect(
      container.querySelector("[data-testid='transcripts-message-search-hit']")?.getAttribute("href"),
    ).toBe("/transcripts/s1?q=inspect");
    expect(repoCard()).toBeNull();
  });

  it("shows an empty state when no messages match", async () => {
    mockMessageSearchResult = {
      data: { hits: [], next_cursor: null },
      error: undefined,
      isLoading: false,
    };
    await renderWithRepos([makeRepo({ repo_key: "neura" })]);
    await typeMessageSearch("xyzzy");
    expect(container.querySelector("[data-testid='transcripts-message-search-empty']")?.textContent).toContain(
      "No messages match “xyzzy”.",
    );
  });
});
