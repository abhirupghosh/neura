import { describe, it, expect } from "vitest";

import { buildConversationFeed } from "../pr-conversation";
import type {
  PRCommentThread,
  PRConversationComment,
  PRInlineComment,
  PRReactions,
  PRReview,
} from "../api/pr-diff";

// --- fixtures --------------------------------------------------------------

const emptyReactions: PRReactions = {
  "+1": 0,
  "-1": 0,
  laugh: 0,
  hooray: 0,
  confused: 0,
  heart: 0,
  rocket: 0,
  eyes: 0,
  total_count: 0,
};

function makeComment(
  overrides: Partial<PRConversationComment> = {}
): PRConversationComment {
  return {
    id: 1,
    node_id: "IC_kw1",
    body: "lgtm",
    author: { login: "alice", type: "User", id: 1 },
    created_at: "2026-05-14T10:00:00Z",
    updated_at: "2026-05-14T10:00:00Z",
    reactions: emptyReactions,
    html_url: "https://github.com/x/y/issues/1#issuecomment-1",
    minimized: false,
    minimized_reason: null,
    ...overrides,
  };
}

function makeReview(overrides: Partial<PRReview> = {}): PRReview {
  return {
    id: 100,
    node_id: "PRR_1",
    author: { login: "devon", type: "User", id: 2 },
    state: "COMMENTED",
    body: "",
    commit_id: "deadbeef",
    submitted_at: "2026-05-14T11:00:00Z",
    html_url: "https://github.com/x/y/pull/1#pullrequestreview-100",
    inline_comment_ids: [],
    ...overrides,
  };
}

function makeInlineComment(
  overrides: Partial<PRInlineComment> = {}
): PRInlineComment {
  return {
    id: 9000,
    node_id: "PRRC_1",
    review_id: 100,
    thread_id: "RT_1",
    in_reply_to_id: null,
    path: "src/foo.ts",
    line: 10,
    original_line: 10,
    side: "RIGHT",
    start_line: null,
    start_side: null,
    diff_hunk: "@@",
    commit_id: "deadbeef",
    original_commit_id: "deadbeef",
    subject_type: "line",
    body: "nit",
    author: { login: "devon", type: "User", id: 2 },
    created_at: "2026-05-14T11:00:01Z",
    updated_at: "2026-05-14T11:00:01Z",
    reactions: emptyReactions,
    html_url: "https://x/y",
    resolved: false,
    resolved_by: null,
    outdated: false,
    collapsed: false,
    minimized: false,
    minimized_reason: null,
    ...overrides,
  };
}

function makeThread(
  rootId: number,
  comments: PRInlineComment[],
  overrides: Partial<PRCommentThread> = {}
): PRCommentThread {
  return {
    rootId,
    threadId: `RT_${rootId}`,
    path: "src/foo.ts",
    line: 10,
    originalLine: 10,
    side: "RIGHT",
    resolved: false,
    resolvedBy: null,
    outdated: false,
    collapsed: false,
    comments,
    ...overrides,
  };
}

// --- tests -----------------------------------------------------------------

describe("buildConversationFeed", () => {
  it("merges comments + reviews in chronological order (oldest first)", () => {
    const c1 = makeComment({ id: 1, created_at: "2026-05-14T09:00:00Z" });
    const c2 = makeComment({ id: 2, created_at: "2026-05-14T12:30:00Z" });
    const r1 = makeReview({
      id: 100,
      submitted_at: "2026-05-14T10:00:00Z",
      state: "APPROVED",
      body: "looks good",
    });
    const r2 = makeReview({
      id: 101,
      submitted_at: "2026-05-14T11:00:00Z",
      state: "CHANGES_REQUESTED",
      body: "see comments",
    });

    const items = buildConversationFeed({
      conversationComments: [c2, c1],
      reviews: [r2, r1],
      inlineThreads: [],
    });

    const order = items.map((i) =>
      i.kind === "comment" ? `c${i.comment.id}` : `r${i.review.id}`
    );
    expect(order).toEqual(["c1", "r100", "r101", "c2"]);
  });

  it("drops empty-body COMMENTED reviews whose only signal is inline findings", () => {
    // This is the PR #84 case: bot reviews wrapping inline findings with no body.
    const inlineRoot = makeInlineComment({ id: 9000 });
    const thread = makeThread(9000, [inlineRoot]);
    const review = makeReview({
      state: "COMMENTED",
      body: "",
      inline_comment_ids: [9000],
    });

    const items = buildConversationFeed({
      conversationComments: [],
      reviews: [review],
      inlineThreads: [thread],
    });

    expect(items).toHaveLength(0);
  });

  it("treats body of only whitespace as empty for the dedup rule", () => {
    const inlineRoot = makeInlineComment({ id: 9000 });
    const thread = makeThread(9000, [inlineRoot]);
    const review = makeReview({
      state: "COMMENTED",
      body: "   \n\t\n  ",
      inline_comment_ids: [9000],
    });

    const items = buildConversationFeed({
      conversationComments: [],
      reviews: [review],
      inlineThreads: [thread],
    });

    expect(items).toHaveLength(0);
  });

  it("keeps a COMMENTED review with a non-empty body", () => {
    const review = makeReview({
      state: "COMMENTED",
      body: "Two high-level concerns…",
      inline_comment_ids: [9000],
    });
    const inlineRoot = makeInlineComment({ id: 9000 });
    const thread = makeThread(9000, [inlineRoot]);

    const items = buildConversationFeed({
      conversationComments: [],
      reviews: [review],
      inlineThreads: [thread],
    });

    expect(items).toHaveLength(1);
    expect(items[0].kind).toBe("review");
  });

  it("keeps an APPROVED review with an empty body — state itself is the signal", () => {
    const review = makeReview({
      state: "APPROVED",
      body: "",
      inline_comment_ids: [],
    });

    const items = buildConversationFeed({
      conversationComments: [],
      reviews: [review],
      inlineThreads: [],
    });

    expect(items).toHaveLength(1);
    expect(items[0].kind).toBe("review");
    if (items[0].kind === "review") {
      expect(items[0].review.state).toBe("APPROVED");
    }
  });

  it("keeps a CHANGES_REQUESTED review with an empty body", () => {
    const review = makeReview({
      state: "CHANGES_REQUESTED",
      body: "",
      inline_comment_ids: [],
    });

    const items = buildConversationFeed({
      conversationComments: [],
      reviews: [review],
      inlineThreads: [],
    });

    expect(items).toHaveLength(1);
  });

  it("aggregates inline-comment summary: 3 ids -> 2 resolved + 1 outdated", () => {
    const resolvedThread = makeThread(
      9000,
      [makeInlineComment({ id: 9000 })],
      { resolved: true }
    );
    const resolvedThread2 = makeThread(
      9001,
      [makeInlineComment({ id: 9001 })],
      { resolved: true }
    );
    const outdatedThread = makeThread(
      9002,
      [makeInlineComment({ id: 9002 })],
      { outdated: true }
    );
    const review = makeReview({
      state: "CHANGES_REQUESTED",
      body: "please address",
      inline_comment_ids: [9000, 9001, 9002],
    });

    const items = buildConversationFeed({
      conversationComments: [],
      reviews: [review],
      inlineThreads: [resolvedThread, resolvedThread2, outdatedThread],
    });

    expect(items).toHaveLength(1);
    if (items[0].kind !== "review") throw new Error("expected review item");
    expect(items[0].inlineCommentSummary).toEqual({
      total: 3,
      resolved: 2,
      outdated: 1,
    });
  });

  it("counts each thread only once even when a review owns multiple of its comments", () => {
    // Reply chain: root + reply both authored by the same reviewer in one review.
    const root = makeInlineComment({ id: 9000 });
    const reply = makeInlineComment({ id: 9001, in_reply_to_id: 9000 });
    const thread = makeThread(9000, [root, reply]);
    const review = makeReview({
      state: "COMMENTED",
      body: "context",
      inline_comment_ids: [9000, 9001],
    });

    const items = buildConversationFeed({
      conversationComments: [],
      reviews: [review],
      inlineThreads: [thread],
    });

    expect(items).toHaveLength(1);
    if (items[0].kind !== "review") throw new Error("expected review item");
    expect(items[0].inlineCommentSummary.total).toBe(1);
  });

  it("resolves firstFindingThreadId to the thread rootId, not the raw inline comment id", () => {
    // When the review's first inline id is a reply, the anchor should still
    // be the thread root (which is what the inline renderer puts in the DOM).
    const root = makeInlineComment({ id: 9000 });
    const reply = makeInlineComment({ id: 9001, in_reply_to_id: 9000 });
    const thread = makeThread(9000, [root, reply]);
    const review = makeReview({
      state: "COMMENTED",
      body: "context",
      // First in the list is the reply (9001), but the anchor should be 9000.
      inline_comment_ids: [9001, 9000],
    });

    const items = buildConversationFeed({
      conversationComments: [],
      reviews: [review],
      inlineThreads: [thread],
    });

    if (items[0]?.kind !== "review") throw new Error("expected review");
    expect(items[0].firstFindingThreadId).toBe(9000);
  });

  it("PR #84 fixture: all four empty-body COMMENTED bot reviews drop from feed", () => {
    // Models the validation-report case verbatim: four bot reviews on a PR,
    // each with state=COMMENTED, empty body, and ≥1 inline finding. Rendering
    // any of them as a card produces the "Review by Bot | (empty) | N
    // findings below" stutter.
    const threads = [9000, 9001, 9002, 9003].map((id) =>
      makeThread(id, [makeInlineComment({ id })])
    );
    const reviews = [100, 101, 102, 103].map((id, idx) =>
      makeReview({
        id,
        author: { login: "github-code-quality[bot]", type: "Bot", id: 999 },
        state: "COMMENTED",
        body: "",
        inline_comment_ids: [9000 + idx],
        submitted_at: `2026-05-14T1${idx}:00:00Z`,
      })
    );

    const items = buildConversationFeed({
      conversationComments: [],
      reviews,
      inlineThreads: threads,
    });

    expect(items).toHaveLength(0);
  });
});
