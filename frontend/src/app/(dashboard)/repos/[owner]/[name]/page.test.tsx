/**
 * Repo hub must not crash when the API omits `repo` (prod:
 * `Cannot read properties of undefined (reading 'html_url')`).
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { RepoHub } from "@/lib/types";

let hubPayload: RepoHub | undefined = { repo: null, gitnexus: null };
let hubError: Error | undefined;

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
  useTelemetryRepos: () => ({ data: { repos: [] }, error: undefined, isLoading: false }),
}));

vi.mock("../../../transcripts/_components/sessions-list", () => ({
  SessionsList: ({ repoKey }: { repoKey: string }) => (
    <div data-testid="sessions-list">{repoKey}</div>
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
});
