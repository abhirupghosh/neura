/**
 * The per-repo transcripts header leads with the repository's pull
 * requests; the experimental 3D file map is demoted to an overflow menu
 * (still reachable, just not competing with the primary action).
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { TelemetryRepo } from "@/lib/api/telemetry";

let telemetryRepos: TelemetryRepo[] = [];

vi.mock("next/link", () => ({
  default: ({
    children,
    ...rest
  }: { children: React.ReactNode } & Record<string, unknown>) => (
    <a {...(rest as Record<string, string>)}>{children}</a>
  ),
}));

vi.mock("next/navigation", () => ({
  useParams: () => ({ repo_key: "platform" }),
}));

vi.mock("@/lib/api/telemetry", () => ({
  UNATTRIBUTED_REPO_KEY: "__none__",
  useTelemetryRepos: () => ({
    data: { repos: telemetryRepos },
    error: undefined,
    isLoading: false,
  }),
}));

// Radix keeps dropdown content unmounted until it is opened, so we render
// it eagerly inside a marked wrapper and assert on *where* a link lives.
vi.mock("@/components/ui/dropdown-menu", () => ({
  DropdownMenu: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="overflow-menu">{children}</div>
  ),
  DropdownMenuTrigger: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="overflow-trigger">{children}</div>
  ),
  DropdownMenuContent: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="overflow-content">{children}</div>
  ),
  DropdownMenuItem: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
}));

vi.mock("../../_components/sessions-list", () => ({
  SessionsList: ({ repoKey }: { repoKey: string }) => (
    <div data-testid="sessions-list">{repoKey}</div>
  ),
}));

import RepoTranscriptsPage from "./page";

let container: HTMLDivElement;
let root: Root;

async function mount(): Promise<void> {
  await act(async () => {
    root.render(<RepoTranscriptsPage />);
  });
}

beforeEach(() => {
  telemetryRepos = [
    {
      repo_key: "platform",
      repo_full_name: "abhirupghosh/platform",
      repo_owner: "abhirupghosh",
      matched: true,
      ambiguous: false,
      session_count: 705,
      last_event_at: "2026-09-20T10:00:00Z",
      tools: [],
    },
  ];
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

describe("RepoTranscriptsPage header actions", () => {
  it("leads with Pull requests, pointing at the hub's PRs tab", async () => {
    await mount();

    const hubLink = container.querySelector("[data-testid='open-repo-hub']");
    expect(hubLink?.getAttribute("href")).toBe(
      "/repos/abhirupghosh/platform?tab=prs",
    );
    expect(hubLink?.textContent).toContain("Pull requests");
    expect(container.textContent).not.toContain("Repository view");
  });

  it("demotes the 3D file map into the overflow menu", async () => {
    await mount();

    const graphLink = container.querySelector("[data-testid='open-repo-graph']");
    expect(graphLink?.getAttribute("href")).toBe("/transcripts/repo/platform/graph");
    expect(graphLink?.textContent).toContain("3D file map (experimental)");
    expect(graphLink?.closest("[data-testid='overflow-content']")).not.toBeNull();
    expect(container.textContent).not.toContain("Session space");
  });

  it("describes the list as sessions in this repository", async () => {
    await mount();

    // Same page scroll as /transcripts: a height-locked root would clip the
    // shared session list once it is no longer its own scrollport.
    expect(container.firstElementChild?.classList.contains("h-full")).toBe(false);

    expect(container.textContent).toContain(
      "Sessions in this repository, newest first.",
    );
    expect(container.querySelector("[data-testid='sessions-list']")?.textContent).toBe(
      "platform",
    );
  });
});
