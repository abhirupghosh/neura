"use client";

import { useCallback, useMemo } from "react";
import useSWR, { useSWRConfig } from "swr";
import { MessageSquareText } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  fetchPRComments,
  fetchPRReviews,
  groupCommentsIntoThreads,
  postPRComment,
  type PRCommentsResponse,
} from "@/lib/api/pr-diff";
import { buildConversationFeed } from "@/lib/pr-conversation";
import { PRCommentComposer } from "@/components/pr-companion/comments/pr-comment-composer";
import {
  handleWriteError,
  insertConversationComment,
  replaceConversationComment,
} from "@/components/pr-companion/comments/pr-write-cache";
import {
  PRWriteProvider,
  type PRWriteToast,
} from "@/components/pr-companion/comments/pr-write-context";
import {
  PrWriteToasts,
  usePrWriteToastBus,
} from "@/components/pr-companion/comments/pr-write-toasts";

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
  const commentsKey = useMemo(
    () => ["pr-comments", owner, repo, prNumber] as const,
    [owner, repo, prNumber],
  );
  const { data: commentsData, mutate: mutateComments } = useSWR(
    commentsKey,
    () => fetchPRComments(owner, repo, prNumber),
    { revalidateOnFocus: false }
  );
  const { data: reviewsData, error: reviewsError } = useSWR(
    ["pr-reviews", owner, repo, prNumber],
    () => fetchPRReviews(owner, repo, prNumber),
    { revalidateOnFocus: false }
  );

  const { mutate: globalMutate } = useSWRConfig();
  const { notify, toasts } = usePrWriteToastBus();

  const writeContextValue = useMemo(
    () => ({
      owner,
      repo,
      number: prNumber,
      commentsKey,
      mutateComments: async (
        fn: (prev: PRCommentsResponse | undefined) => PRCommentsResponse | undefined,
      ) =>
        mutateComments(fn, {
          revalidate: false,
          populateCache: true,
        }),
      refetchAfterStaleSha: async () => {
        await Promise.all([
          mutateComments(),
          globalMutate(["pr-files", owner, repo, prNumber]),
          globalMutate(["pr-diff", owner, repo, prNumber]),
          globalMutate(["pr-reviews", owner, repo, prNumber]),
        ]);
      },
      notify: (toast: PRWriteToast) => notify(toast),
    }),
    [owner, repo, prNumber, commentsKey, mutateComments, globalMutate, notify],
  );

  const handleConversationSubmit = useCallback(
    async (body: string) => {
      const synthetic = buildSyntheticConversation(body);
      await mutateComments(
        (prev: PRCommentsResponse | undefined) =>
          insertConversationComment(prev, synthetic),
        { revalidate: false, populateCache: true },
      );
      try {
        const real = await postPRComment(owner, repo, prNumber, {
          kind: "conversation",
          body,
        });
        await mutateComments(
          (prev: PRCommentsResponse | undefined) =>
            replaceConversationComment(prev, synthetic.id, real as typeof synthetic),
          { revalidate: false, populateCache: true },
        );
        notify({ message: "Comment posted", tone: "success" });
      } catch (err) {
        await mutateComments(
          (prev: PRCommentsResponse | undefined) =>
            replaceConversationComment(prev, synthetic.id, null),
          { revalidate: false, populateCache: true },
        );
        await handleWriteError(err, writeContextValue);
        throw err;
      }
    },
    [mutateComments, notify, owner, prNumber, repo, writeContextValue],
  );

  const inlineThreads = useMemo(
    () =>
      Array.isArray(commentsData?.inline)
        ? groupCommentsIntoThreads(commentsData.inline)
        : [],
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
    <PRWriteProvider value={writeContextValue}>
    <PrWriteToasts toasts={toasts} />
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
            className="border-surface-error-border bg-surface-error text-[10px] text-surface-error-foreground"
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

      {/*
        Sticky-ish composer at the bottom of the panel — anchors any PR-level
        comment the user wants to leave outside the inline diff. Always
        present (no toggle); the Conversation panel is already a "discuss
        this PR" surface so an idle textarea reinforces the affordance.
      */}
      <div className="mt-4 border-t pt-3">
        <PRCommentComposer
          placeholder="Leave a PR-level comment…"
          submitLabel="Comment"
          onSubmit={handleConversationSubmit}
          data-testid="pr-conversation-composer"
        />
      </div>
    </section>
    </PRWriteProvider>
  );
}

/**
 * Synthetic conversation-comment row for the optimistic insert. Mirrors
 * the GitHub conversation-comment shape with `pending: true` so the
 * renderer dims it. Negative id collision-free with real GitHub ids.
 */
let syntheticConversationCounter = -10_000_000;
function buildSyntheticConversation(body: string): import("@/lib/api/pr-diff").PRConversationComment {
  const id = syntheticConversationCounter;
  syntheticConversationCounter -= 1;
  const nowIso = new Date().toISOString();
  return {
    id,
    node_id: `synthetic-conversation:${id}`,
    body,
    author: { login: "you", type: "User", id: 0 },
    created_at: nowIso,
    updated_at: nowIso,
    reactions: {
      "+1": 0,
      "-1": 0,
      laugh: 0,
      hooray: 0,
      confused: 0,
      heart: 0,
      rocket: 0,
      eyes: 0,
      total_count: 0,
    },
    html_url: "",
    minimized: false,
    minimized_reason: null,
    pending: true,
  };
}

function feedItemKey(
  item: ReturnType<typeof buildConversationFeed>[number]
): string {
  return item.kind === "comment"
    ? `comment-${item.comment.id}`
    : `review-${item.review.id}`;
}
