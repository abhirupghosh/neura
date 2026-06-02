import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PRList } from "../pr-list";
import { getPR, getPRComments, listPRs, syncRepo } from "@/lib/api/github";
import type {
  GitHubPR,
  GitHubPRCommentsResponse,
  GitHubPRSummary,
  GitHubPRSummaryListResponse,
  GitHubPRState,
} from "@/lib/types";

vi.mock("@/lib/api/github", () => ({
  getPR: vi.fn(),
  getPRComments: vi.fn(),
  listPRs: vi.fn(),
  syncRepo: vi.fn(),
}));

vi.mock("@/hooks/use-is-mobile", () => ({
  useIsMobile: () => false,
}));

vi.mock("streamdown", () => ({
  Streamdown: ({ children }: { children: React.ReactNode }) => children,
}));

vi.mock("@streamdown/code", () => ({
  code: {},
}));

function makePRSummary(overrides: Partial<GitHubPRSummary> = {}): GitHubPRSummary {
  return {
    id: "pr-123",
    project_id: "proj-1",
    repo_full_name: "platform/neura",
    pr_number: 123,
    title: "Trim GitHub PR payloads",
    state: "open",
    draft: false,
    author_login: "octo",
    author_avatar_url: null,
    base_branch: "main",
    head_branch: "payload-summary",
    additions: 10,
    deletions: 2,
    changed_files: 3,
    comment_count: 1,
    review_comment_count: 1,
    review_count: 0,
    url: "https://github.com/abhirupghosh/neura/pull/123",
    created_at_remote: "2026-06-01T00:00:00Z",
    updated_at_remote: "2026-06-02T00:00:00Z",
    merged_at_remote: null,
    closed_at_remote: null,
    ...overrides,
  };
}

function makeFullPR(overrides: Partial<GitHubPR> = {}): GitHubPR {
  return {
    ...makePRSummary(overrides),
    body: "Full PR body",
    labels_json: "[]",
    ...overrides,
  };
}

function makePRPage(
  prs: GitHubPRSummary[],
  nextCursor: string | null = null,
): GitHubPRSummaryListResponse {
  return { prs, next_cursor: nextCursor };
}

function makeComments(): GitHubPRCommentsResponse {
  return {
    issue_comments: [],
    review_comments: [],
    reviews: [],
    next_cursor: null,
  };
}

function setSelectValue(select: HTMLSelectElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value")!.set!;
  setter.call(select, value);
  select.dispatchEvent(new Event("change", { bubbles: true }));
}

async function runTimersAndFlush(): Promise<void> {
  await act(async () => {
    vi.runOnlyPendingTimers();
  });
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

const listPRsMock = vi.mocked(
  listPRs as (
    projectId: string,
    opts: {
      state: GitHubPRState | "all";
      view: "summary";
      limit: number;
      cursor?: string;
    },
  ) => Promise<GitHubPRSummaryListResponse>,
);
const getPRMock = vi.mocked(getPR);
const getPRCommentsMock = vi.mocked(getPRComments);
const syncRepoMock = vi.mocked(syncRepo);

describe("PRList", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    vi.useFakeTimers();
    listPRsMock.mockResolvedValue(makePRPage([]));
    getPRMock.mockResolvedValue(makeFullPR());
    getPRCommentsMock.mockResolvedValue(makeComments());
    syncRepoMock.mockResolvedValue({ status: "queued" });
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => {
      root.unmount();
    });
    container.remove();
    vi.clearAllMocks();
    vi.useRealTimers();
  });

  it("requests summary PR pages by state, appends cursors, and opens repo-disambiguated detail", async () => {
    listPRsMock
      .mockResolvedValueOnce(makePRPage([makePRSummary()], "cursor-2"))
      .mockResolvedValueOnce(
        makePRPage([
          makePRSummary({
            id: "pr-open",
            pr_number: 124,
            title: "Open summary PR",
          }),
        ], "open-cursor-2"),
      )
      .mockResolvedValueOnce(
        makePRPage([
          makePRSummary({
            id: "pr-merged",
            pr_number: 125,
            title: "Merged summary PR",
            state: "merged",
          }),
        ], "merged-cursor-2"),
      )
      .mockResolvedValueOnce(
        makePRPage([
          makePRSummary({
            id: "pr-merged-2",
            pr_number: 126,
            title: "Merged cursor page",
            state: "merged",
          }),
        ]),
      );

    await act(async () => {
      root.render(<PRList projectId="proj-1" />);
    });
    await runTimersAndFlush();

    expect(listPRsMock).toHaveBeenLastCalledWith("proj-1", {
      state: "all",
      view: "summary",
      limit: 50,
      cursor: undefined,
    });
    expect(container.textContent).toContain("Trim GitHub PR payloads");

    listPRsMock.mockClear();
    const select = container.querySelector<HTMLSelectElement>("select");
    expect(select).not.toBeNull();

    await act(async () => {
      setSelectValue(select!, "open");
    });
    await runTimersAndFlush();

    expect(listPRsMock).toHaveBeenLastCalledWith("proj-1", {
      state: "open",
      view: "summary",
      limit: 50,
      cursor: undefined,
    });
    expect(container.textContent).toContain("Open summary PR");

    listPRsMock.mockClear();
    const nextSelect = container.querySelector<HTMLSelectElement>("select");
    expect(nextSelect).not.toBeNull();
    await act(async () => {
      setSelectValue(nextSelect!, "merged");
    });
    await runTimersAndFlush();

    expect(listPRsMock).toHaveBeenLastCalledWith("proj-1", {
      state: "merged",
      view: "summary",
      limit: 50,
      cursor: undefined,
    });
    expect(container.textContent).toContain("Merged summary PR");

    listPRsMock.mockClear();
    const loadMoreButton = [...container.querySelectorAll("button")].find(
      (button) => button.textContent === "Load more",
    );
    expect(loadMoreButton).toBeTruthy();

    await act(async () => {
      loadMoreButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await runTimersAndFlush();

    expect(listPRsMock).toHaveBeenLastCalledWith("proj-1", {
      state: "merged",
      view: "summary",
      limit: 50,
      cursor: "merged-cursor-2",
    });
    expect(container.textContent).toContain("Merged summary PR");
    expect(container.textContent).toContain("Merged cursor page");

    const row = [...container.querySelectorAll("tr")].find((tr) =>
      tr.textContent?.includes("Merged summary PR"),
    );
    expect(row).toBeTruthy();

    await act(async () => {
      row?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await runTimersAndFlush();

    expect(getPRMock).toHaveBeenLastCalledWith("proj-1", 125, {
      repo: "platform/neura",
    });
    expect(getPRCommentsMock).toHaveBeenLastCalledWith("proj-1", 125, {
      repo: "platform/neura",
      kind: "issue_comment",
      limit: 50,
      cursor: undefined,
    });
  });
});
