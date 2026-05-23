/**
 * Pure helpers for the PR Companion Conversation panel (Phase 6).
 *
 * Merges GitHub's conversation (issue-level) comments and review submissions
 * into a single chronologically-sorted feed, while suppressing the
 * "empty COMMENTED review" cards that exist only as a container for inline
 * findings — those are already rendered on the diff.
 *
 * Validated against PR abhirupghosh/neura#84 (4 reviews, 3 of them
 * COMMENTED with empty body purely wrapping inline findings — see Phase 6
 * commit body and the unit tests in `__tests__/pr-conversation.test.ts`).
 */

import type {
  PRCommentThread,
  PRConversationComment,
  PRReview,
} from "@/lib/api/pr-diff";

/**
 * Per-review summary of the inline findings the review authored, projected
 * against the current grouped-thread state. Counts are independent — a
 * thread can be both resolved and outdated.
 */
export interface PRReviewInlineSummary {
  total: number;
  resolved: number;
  outdated: number;
}

export type PRConversationItem =
  | {
      kind: "comment";
      /** ISO timestamp; identical to `comment.created_at`, hoisted for sort. */
      createdAt: string;
      comment: PRConversationComment;
    }
  | {
      kind: "review";
      /** ISO timestamp; identical to `review.submitted_at`, hoisted for sort. */
      createdAt: string;
      review: PRReview;
      inlineCommentSummary: PRReviewInlineSummary;
      /**
       * Root id of the first inline thread this review owns, or null if it
       * owns no inline findings. The Conversation panel uses this to scroll
       * the diff to the corresponding `#pr-comment-thread-{rootId}` anchor.
       * Falls back to the raw inline comment id if no matching thread is
       * found, so the scroll still resolves when the thread state is stale.
       */
      firstFindingThreadId: number | null;
    };

interface BuildArgs {
  conversationComments: PRConversationComment[];
  reviews: PRReview[];
  /**
   * Threads as produced by `groupCommentsIntoThreads`. Used to compute the
   * resolved/outdated counts on each review card and to decide whether an
   * empty COMMENTED review collapses into the diff annotations.
   */
  inlineThreads: PRCommentThread[];
}

/**
 * Merge conversation comments + reviews into a single timeline.
 *
 * Rules:
 *   1. Each conversation comment becomes a `{kind: 'comment'}` item.
 *   2. For each review, we compute an inline-finding summary by intersecting
 *      `review.inline_comment_ids` against the inline threads. A thread
 *      matches when any of its comments' ids are in the review's id list.
 *   3. **Dedup rule** — drop reviews where:
 *        - `state === 'COMMENTED'` AND
 *        - `body` is empty (whitespace-trimmed) AND
 *        - the review has at least one inline finding.
 *      These reviews are bot wrappers around inline findings; rendering them
 *      as a card produces the "Review by Bot | (empty) | 12 findings below"
 *      stutter highlighted in the Phase-6 validation report.
 *   4. A review with empty body but `state` of APPROVED / CHANGES_REQUESTED /
 *      DISMISSED / PENDING is kept — the state itself carries signal.
 *   5. The merged list is sorted by `createdAt` ascending (oldest first), to
 *      match GitHub's Conversation tab.
 */
export function buildConversationFeed({
  conversationComments,
  reviews,
  inlineThreads,
}: BuildArgs): PRConversationItem[] {
  // Build an O(1) lookup from inline-comment id to its containing thread so
  // we can count resolved/outdated per review without an O(R × T × C) scan.
  const threadByCommentId = new Map<number, PRCommentThread>();
  for (const thread of inlineThreads) {
    for (const c of thread.comments) {
      threadByCommentId.set(c.id, thread);
    }
  }

  const items: PRConversationItem[] = [];

  for (const comment of conversationComments) {
    items.push({
      kind: "comment",
      createdAt: comment.created_at,
      comment,
    });
  }

  for (const review of reviews) {
    const summary = summarizeReviewInlineComments(review, threadByCommentId);
    const bodyHasContent = (review.body ?? "").trim().length > 0;
    const isEmptyCommentedWrapper =
      review.state === "COMMENTED" && !bodyHasContent && summary.total > 0;
    if (isEmptyCommentedWrapper) {
      // Inline findings already render on the diff — no card needed.
      continue;
    }
    items.push({
      kind: "review",
      createdAt: review.submitted_at,
      review,
      inlineCommentSummary: summary,
      firstFindingThreadId: resolveFirstFindingThreadId(review, threadByCommentId),
    });
  }

  // Stable chronological order. localeCompare on ISO 8601 strings is byte-wise
  // ascending which matches numeric time ordering.
  items.sort((a, b) => a.createdAt.localeCompare(b.createdAt));
  return items;
}

/**
 * Count total / resolved / outdated inline threads attributable to a review.
 *
 * A review "owns" a thread if any of the thread's comments have an id in
 * `review.inline_comment_ids`. Each thread is counted at most once, even if
 * multiple of its comments are in the review (which can happen for reply
 * chains authored by the same reviewer).
 */
/**
 * Resolve the root thread id for the first inline finding a review owns.
 *
 * We iterate `inline_comment_ids` in order; the first one that maps to a
 * known thread wins. If none of the ids resolve (stale GraphQL state), we
 * fall back to the raw first comment id so the scroll target at least has
 * a chance to match the DOM anchor (which is keyed on the comment id).
 */
function resolveFirstFindingThreadId(
  review: PRReview,
  threadByCommentId: Map<number, PRCommentThread>
): number | null {
  const ids = review.inline_comment_ids ?? [];
  if (ids.length === 0) return null;
  for (const cid of ids) {
    const thread = threadByCommentId.get(cid);
    if (thread) return thread.rootId;
  }
  return ids[0] ?? null;
}

function summarizeReviewInlineComments(
  review: PRReview,
  threadByCommentId: Map<number, PRCommentThread>
): PRReviewInlineSummary {
  const seen = new Set<number>();
  let resolved = 0;
  let outdated = 0;
  for (const cid of review.inline_comment_ids ?? []) {
    const thread = threadByCommentId.get(cid);
    if (!thread) continue;
    if (seen.has(thread.rootId)) continue;
    seen.add(thread.rootId);
    if (thread.resolved) resolved++;
    if (thread.outdated) outdated++;
  }
  return { total: seen.size, resolved, outdated };
}
