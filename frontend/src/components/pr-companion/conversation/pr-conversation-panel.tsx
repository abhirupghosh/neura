"use client";

import { useMemo } from "react";
import useSWR from "swr";
import { MessageSquareText } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  fetchPRComments,
  fetchPRReviews,
  groupCommentsIntoThreads,
} from "@/lib/api/pr-diff";
import { buildConversationFeed } from "@/lib/pr-conversation";

import { PrConversationCommentCard } from "./pr-conversation-comment-card";
import { PrReviewCard } from "./pr-review-card";

interface PrConversationPanelProps {
  owner: string;
  repo: string;
  prNumber: number;
}

/**
 * Conversation feed: PR-level issue comments + review submissions interleaved
 * chronologically. Companion to the diff viewer; the diff still owns inline
 * findings (Phase 5), so review submissions that exist purely as inline
 * wrappers are suppressed here to avoid duplicate "Bot finding 1/2/3..."
 * stutter.
 *
 * Uses the same SWR cache key as the diff view for `/comments` so the second
 * mount is free (cf. Phase 5's `pr-comments` key in pr-diff-view.tsx).
 */
export function PrConversationPanel({ owner, repo, prNumber }: PrConversationPanelProps) {
  const { data: commentsData } = useSWR(
    ["pr-comments", owner, repo, prNumber],
    () => fetchPRComments(owner, repo, prNumber),
    { revalidateOnFocus: false }
  );
  const { data: reviewsData, error: reviewsError } = useSWR(
    ["pr-reviews", owner, repo, prNumber],
    () => fetchPRReviews(owner, repo, prNumber),
    { revalidateOnFocus: false }
  );

  const inlineThreads = useMemo(
    () => (commentsData ? groupCommentsIntoThreads(commentsData.inline) : []),
    [commentsData]
  );

  const items = useMemo(() => {
    if (!commentsData && !reviewsData) return [];
    return buildConversationFeed({
      conversationComments: commentsData?.conversation ?? [],
      reviews: reviewsData?.reviews ?? [],
      inlineThreads,
    });
  }, [commentsData, reviewsData, inlineThreads]);

  const counts = useMemo(() => {
    let comments = 0;
    let reviews = 0;
    for (const it of items) {
      if (it.kind === "comment") comments++;
      else reviews++;
    }
    return { comments, reviews };
  }, [items]);

  const loading = !commentsData && !reviewsData && !reviewsError;
  const empty = !loading && items.length === 0;

  return (
    <section
      aria-labelledby="pr-conversation-heading"
      data-testid="pr-conversation-panel"
      className="rounded-lg border bg-card p-4 text-card-foreground"
    >
      <header className="flex flex-wrap items-start justify-between gap-3 border-b pb-3">
        <div className="flex min-w-0 items-start gap-2">
          <div className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-md bg-muted">
            <MessageSquareText className="size-4 text-muted-foreground" aria-hidden />
          </div>
          <div className="min-w-0">
            <h2 id="pr-conversation-heading" className="text-base font-semibold">
              Conversation
            </h2>
            <p className="mt-0.5 text-sm text-muted-foreground">
              PR-level discussion and review submissions. Inline findings render on the diff above.
            </p>
            {!loading ? (
              <p
                className="mt-1 text-xs text-muted-foreground"
                data-testid="pr-conversation-summary"
              >
                {counts.comments} {counts.comments === 1 ? "comment" : "comments"} ·{" "}
                {counts.reviews} {counts.reviews === 1 ? "review" : "reviews"}
              </p>
            ) : null}
          </div>
        </div>
        {reviewsError ? (
          <Badge
            variant="outline"
            className="border-red-500/50 bg-red-500/10 text-[10px] text-red-700 dark:text-red-300"
          >
            Reviews fetch failed
          </Badge>
        ) : null}
      </header>

      {loading ? (
        <div className="mt-4 space-y-2">
          <div className="h-16 animate-pulse rounded-md border bg-muted/60" />
          <div className="h-16 animate-pulse rounded-md border bg-muted/60" />
        </div>
      ) : empty ? (
        <div
          className="mt-4 rounded-md border border-dashed bg-muted/30 px-3 py-4 text-center text-sm text-muted-foreground"
          data-testid="pr-conversation-empty"
        >
          No PR-level comments or review submissions yet.
        </div>
      ) : (
        <ol className="mt-4 space-y-3">
          {items.map((item) => (
            <li key={feedItemKey(item)}>
              {item.kind === "comment" ? (
                <PrConversationCommentCard comment={item.comment} />
              ) : (
                <PrReviewCard
                  review={item.review}
                  inlineCommentSummary={item.inlineCommentSummary}
                  firstFindingThreadId={item.firstFindingThreadId}
                />
              )}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function feedItemKey(
  item: ReturnType<typeof buildConversationFeed>[number]
): string {
  return item.kind === "comment"
    ? `comment-${item.comment.id}`
    : `review-${item.review.id}`;
}
