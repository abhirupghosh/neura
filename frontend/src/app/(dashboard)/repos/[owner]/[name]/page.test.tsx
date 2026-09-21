/**
 * Repo hub must not crash when the API omits `repo` (prod:
 * `Cannot read properties of undefined (reading 'html_url')`).
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { TelemetryRepo } from "@/lib/api/telemetry";
import type { RepoHub } from "@/lib/types";

let hubPayload: RepoHub | undefined = { repo: null, gitnexus: null };
let hubError: Error | undefined;
let telemetryRepos: TelemetryRepo[] = [];
let telemetryLoading = false;

vi.mock("next/link", () => ({
  default: ({
    children,
    href,
  }: {
    children: React.ReactNode;
    href: string;
  }) => <a href={href}>{children}</a>,
}));

vi.mock("next/navigation", () => ({
  useParams: () => ({ owner: "abhirupghosh", name: "platform" }),
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("swr", () => ({
  default: (key: unknown) => {
    if (Array.isArray(key) && key[0] === "repo-hub") {
      return { data: hubPayload, error: hubError, isLoading: false };
    }
    return { data: undefined, error: undefined, isLoading: false, mutate: vi.fn() };
  },
}));

vi.mock("@/lib/api/telemetry", () => ({
  useTelemetryRepos: () => ({
    data: telemetryLoading ? undefined : { repos: telemetryRepos },
    error: undefined,
    isLoading: telemetryLoading,
  }),
}));

vi.mock("../../../transcripts/_components/sessions-list", () => ({
  SessionsList: ({
    repoKey,
    emptyHeading,
  }: {
    repoKey: string;
    emptyHeading?: string;
  }) => (
    <div data-testid="sessions-list" data-empty-heading={emptyHeading}>
      {repoKey}
    </div>
  ),
}));

import RepoHubPage from "./page";

let container: HTMLDivElement;
let root: Root;

async function mount(): Promise<void> {
  await act(async () => {
    root.render(<RepoHubPage />);
  });
}

beforeEach(() => {
  hubPayload = { repo: null, gitnexus: null };
  hubError = undefined;
  telemetryRepos = [];
  telemetryLoading = false;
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

describe("RepoHubPage", () => {
  it("does not throw when the hub payload has no repo", async () => {
    await expect(mount()).resolves.toBeUndefined();
    expect(container.textContent).toContain("platform");
    expect(container.querySelector("a[href='https://github.com/abhirupghosh/platform']")).not.toBeNull();
    expect(container.querySelector("[data-testid='sessions-list']")?.textContent).toBe(
      "abhirupghosh/platform",
    );
  });

  it("still renders transcripts when the hub request failed", async () => {
    hubPayload = undefined;
    hubError = new Error("Repository not found");
    await expect(mount()).resolves.toBeUndefined();
    expect(container.textContent).toContain("Could not load this repository");
    expect(container.querySelector("[data-testid='sessions-list']")?.textContent).toBe(
      "abhirupghosh/platform",
    );
  });

  it("keys the transcripts list on the telemetry repo_key, not owner/name", async () => {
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
    await mount();

    // Header count and list must agree: both resolve through the same row.
    expect(
      container.querySelector("[data-testid='repo-hub-session-count']")?.textContent,
    ).toContain("705");
    expect(container.querySelector("[data-testid='sessions-list']")?.textContent).toBe(
      "platform",
    );
    // A non-zero count must never sit above "no sessions yet" copy.
    expect(
      container
        .querySelector("[data-testid='sessions-list']")
        ?.getAttribute("data-empty-heading"),
    ).toBe("No sessions match these filters");
  });

  it("shows a skeleton instead of a wrongly-keyed list while the rollup loads", async () => {
    telemetryLoading = true;
    await mount();

    expect(container.querySelector("[data-testid='sessions-list']")).toBeNull();
    expect(container.querySelector(".animate-pulse")).not.toBeNull();
  });

  it("headlines the count the rolled-up list can actually reach", async () => {
    // The roll-up default re-opened the count-vs-list split-brain from the
    // other side: the list folds subagent runs under their parent, so a
    // header printing every session advertised 705 above a list that tops
    // out at the 142 parents. The headline is the reachable number; the
    // folded remainder is disclosed beside it rather than dropped.
    telemetryRepos = [
      {
        repo_key: "platform",
        repo_full_name: "abhirupghosh/platform",
        repo_owner: "abhirupghosh",
        matched: true,
        ambiguous: false,
        session_count: 705,
        root_session_count: 142,
        last_event_at: "2026-09-20T10:00:00Z",
        tools: [],
      },
    ];
    await mount();

    const header = container.querySelector(
      "[data-testid='repo-hub-session-count']",
    );
    expect(header?.textContent).toContain("142 sessions");
    expect(header?.textContent).toContain("+563 subagent");
    expect(header?.textContent).not.toContain("705");
    expect(header?.getAttribute("title")).toContain("563 subagent runs");
  });

  it("falls back to the total when the backend omits the root count", async () => {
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
    await mount();

    const header = container.querySelector(
      "[data-testid='repo-hub-session-count']",
    );
    expect(header?.textContent).toContain("705 sessions");
    // Nothing is known to be folded, so no invented breakdown.
    expect(header?.textContent).not.toContain("subagent");
  });
});
