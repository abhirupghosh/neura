import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PRDetail } from "../pr-detail";
import { getPR, getPRComments } from "@/lib/api/github";
import type {
  GitHubPR,
  GitHubPRComment,
  GitHubPRCommentsResponse,
  GitHubPRSummary,
} from "@/lib/types";

vi.mock("@/lib/api/github", () => ({
  getPR: vi.fn(),
  getPRComments: vi.fn(),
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
    review_comment_count: 2,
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

function makeComment(
  id: string,
  overrides: Partial<GitHubPRComment> = {},
): GitHubPRComment {
  return {
    id,
    github_comment_id: Number(id.replace(/\D/g, "")) || 1,
    kind: "issue_comment",
    author_login: "octo",
    author_avatar_url: null,
    body: `Comment ${id}`,
    path: null,
    diff_hunk: null,
    url: `https://github.com/abhirupghosh/neura/pull/123#${id}`,
    created_at_remote: "2026-06-02T00:00:00Z",
    ...overrides,
  };
}

function makeComments(
  overrides: Partial<GitHubPRCommentsResponse> = {},
): GitHubPRCommentsResponse {
  return {
    issue_comments: [],
    review_comments: [],
    reviews: [],
    next_cursor: null,
    ...overrides,
  };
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

const getPRMock = vi.mocked(getPR);
const getPRCommentsMock = vi.mocked(getPRComments);

describe("PRDetail", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    vi.useFakeTimers();
    getPRMock.mockResolvedValue(makeFullPR());
    getPRCommentsMock.mockResolvedValue(makeComments());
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

  it("fetches full PR details, switches comment kind, and cursor-appends active tab comments", async () => {
    getPRCommentsMock
      .mockResolvedValueOnce(
        makeComments({
          issue_comments: [
            makeComment("issue-1", {
              body: "Initial issue comment",
            }),
          ],
        }),
      )
      .mockResolvedValueOnce(
        makeComments({
          review_comments: [
            makeComment("review-1", {
              kind: "review_comment",
              body: "Initial review comment",
              path: "frontend/page.tsx",
            }),
          ],
          next_cursor: "review-cursor-2",
        }),
      )
      .mockResolvedValueOnce(
        makeComments({
          review_comments: [
            makeComment("review-2", {
              kind: "review_comment",
              body: "Next review comment",
              path: "frontend/next.tsx",
            }),
          ],
        }),
      );

    await act(async () => {
      root.render(
        <PRDetail
          pr={makePRSummary()}
          projectId="proj-1"
          onClose={() => {}}
        />,
      );
    });
    await runTimersAndFlush();

    expect(getPRMock).toHaveBeenLastCalledWith("proj-1", 123, {
      repo: "platform/neura",
    });
    expect(getPRCommentsMock).toHaveBeenLastCalledWith("proj-1", 123, {
      repo: "platform/neura",
      kind: "issue_comment",
      limit: 50,
      cursor: undefined,
    });
    expect(container.textContent).toContain("Initial issue comment");

    getPRCommentsMock.mockClear();
    const reviewTab = [...container.querySelectorAll("button")].find(
      (button) => button.textContent?.includes("Review comments"),
    );
    expect(reviewTab).toBeTruthy();

    await act(async () => {
      reviewTab?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await runTimersAndFlush();

    expect(getPRCommentsMock).toHaveBeenLastCalledWith("proj-1", 123, {
      repo: "platform/neura",
      kind: "review_comment",
      limit: 50,
      cursor: undefined,
    });
    expect(container.textContent).toContain("Initial review comment");

    getPRCommentsMock.mockClear();
    const detailContent = container.querySelector('[data-testid="pr-detail-content"]');
    expect(detailContent).not.toBeNull();
    const loadMoreButton = [...detailContent!.querySelectorAll("button")].find(
      (button) => button.textContent === "Load more",
    );
    expect(loadMoreButton).toBeTruthy();

    await act(async () => {
      loadMoreButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await runTimersAndFlush();

    expect(getPRCommentsMock).toHaveBeenLastCalledWith("proj-1", 123, {
      repo: "platform/neura",
      kind: "review_comment",
      limit: 50,
      cursor: "review-cursor-2",
    });
    expect(container.textContent).toContain("Initial review comment");
    expect(container.textContent).toContain("Next review comment");
  });
});
