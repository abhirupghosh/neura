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

vi.mock("@/lib/api/telemetry", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/telemetry")>();
  return {
    ...actual,
    useTelemetryRepos: () => mockReposResult,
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
