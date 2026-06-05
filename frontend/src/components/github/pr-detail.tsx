"use client";

import { useCallback, useEffect, useMemo, useReducer, useState } from "react";
import { ArrowLeft, ExternalLink, X } from "lucide-react";
import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { useIsMobile } from "@/hooks/use-is-mobile";
import { getPR, getPRComments } from "@/lib/api/github";
import { formatTimeAgo } from "@/lib/utils/time";
import type {
  GitHubPR,
  GitHubPRComment,
  GitHubPRCommentKind,
  GitHubPRCommentsResponse,
  GitHubPRReview,
  GitHubPRState,
  GitHubPRSummary,
  GitHubReviewState,
} from "@/lib/types";

interface PRDetailProps {
  pr: GitHubPR | GitHubPRSummary;
  projectId: string;
  onClose: () => void;
}

const STATE_BADGE: Record<GitHubPRState, string> = {
  open: "bg-surface-success text-surface-success-foreground border-surface-success-border",
  merged: "bg-accent text-accent-foreground border-border",
  closed: "bg-surface-error text-surface-error-foreground border-surface-error-border",
};

const REVIEW_STATE_BADGE: Record<GitHubReviewState, string> = {
  approved: "bg-surface-success text-surface-success-foreground border-surface-success-border",
  changes_requested: "bg-surface-error text-surface-error-foreground border-surface-error-border",
  commented: "bg-muted text-muted-foreground border-border",
  dismissed: "bg-muted text-muted-foreground border-border",
};

type CommentTab = "issue_comments" | "review_comments" | "reviews";

const STREAMDOWN_PLUGINS = { code };
const COMMENT_PAGE_LIMIT = 50;

const EMPTY_COMMENTS: GitHubPRCommentsResponse = {
  issue_comments: [],
  review_comments: [],
  reviews: [],
  next_cursor: null,
};

const COMMENT_TAB_KIND: Record<CommentTab, GitHubPRCommentKind> = {
  issue_comments: "issue_comment",
  review_comments: "review_comment",
  reviews: "review",
};

interface PRDetailState {
  fullPR: GitHubPR | null;
  fullPRError: string | null;
  comments: GitHubPRCommentsResponse;
  loadingComments: boolean;
  commentsError: string | null;
  loadedTabs: Record<CommentTab, boolean>;
  nextCursorByTab: Record<CommentTab, string | null>;
}

type PRDetailAction =
  | { type: "full-pr-loading" }
  | { type: "full-pr-loaded"; pr: GitHubPR }
  | { type: "full-pr-error"; message: string }
  | { type: "comments-loading" }
  | {
      type: "comments-loaded";
      tab: CommentTab;
      response: GitHubPRCommentsResponse;
      append: boolean;
    }
  | { type: "comments-error"; message: string };

const INITIAL_LOADED_TABS: Record<CommentTab, boolean> = {
  issue_comments: false,
  review_comments: false,
  reviews: false,
};

const INITIAL_NEXT_CURSORS: Record<CommentTab, string | null> = {
  issue_comments: null,
  review_comments: null,
  reviews: null,
};

const INITIAL_DETAIL_STATE: PRDetailState = {
  fullPR: null,
  fullPRError: null,
  comments: EMPTY_COMMENTS,
  loadingComments: true,
  commentsError: null,
  loadedTabs: INITIAL_LOADED_TABS,
  nextCursorByTab: INITIAL_NEXT_CURSORS,
};

function prDetailReducer(
  state: PRDetailState,
  action: PRDetailAction,
): PRDetailState {
  switch (action.type) {
    case "full-pr-loading":
      return { ...state, fullPRError: null };
    case "full-pr-loaded":
      return { ...state, fullPR: action.pr };
    case "full-pr-error":
      return { ...state, fullPRError: action.message };
    case "comments-loading":
      return { ...state, loadingComments: true, commentsError: null };
    case "comments-loaded": {
      const comments = mergeComments(
        state.comments,
        action.tab,
        action.response,
        action.append,
      );
      return {
        ...state,
        comments,
        loadingComments: false,
        nextCursorByTab: {
          ...state.nextCursorByTab,
          [action.tab]: action.response.next_cursor ?? null,
        },
        loadedTabs: { ...state.loadedTabs, [action.tab]: true },
      };
    }
    case "comments-error":
      return {
        ...state,
        loadingComments: false,
        commentsError: action.message,
      };
  }
}

function mergeComments(
  previous: GitHubPRCommentsResponse,
  tab: CommentTab,
  response: GitHubPRCommentsResponse,
  append: boolean,
): GitHubPRCommentsResponse {
  if (tab === "issue_comments") {
    return {
      ...previous,
      issue_comments: append
        ? [...previous.issue_comments, ...response.issue_comments]
        : response.issue_comments,
    };
  }
  if (tab === "review_comments") {
    return {
      ...previous,
      review_comments: append
        ? [...previous.review_comments, ...response.review_comments]
        : response.review_comments,
    };
  }
  return {
    ...previous,
    reviews: append ? [...previous.reviews, ...response.reviews] : response.reviews,
  };
}

export function PRDetail({ pr, projectId, onClose }: PRDetailProps) {
  const [state, dispatch] = useReducer(prDetailReducer, INITIAL_DETAIL_STATE);
  const [tab, setTab] = useState<CommentTab>("issue_comments");
  const isMobile = useIsMobile();
  const {
    fullPR,
    fullPRError,
    comments,
    loadingComments,
    commentsError,
    loadedTabs,
    nextCursorByTab,
  } = state;
  const displayPR = fullPR ?? pr;

  const fetchComments = useCallback((cursor?: string) => {
    const currentTab = tab;
    dispatch({ type: "comments-loading" });
    getPRComments(projectId, pr.pr_number, {
      repo: pr.repo_full_name,
      kind: COMMENT_TAB_KIND[currentTab],
      limit: COMMENT_PAGE_LIMIT,
      cursor,
    })
      .then((res) => {
        dispatch({
          type: "comments-loaded",
          tab: currentTab,
          response: res,
          append: Boolean(cursor),
        });
      })
      .catch((err) => {
        dispatch({
          type: "comments-error",
          message:
            err instanceof Error ? err.message : "Failed to load comments",
        });
      });
  }, [projectId, pr.pr_number, pr.repo_full_name, tab]);

  const fetchFullPR = useCallback(() => {
    dispatch({ type: "full-pr-loading" });
    getPR(projectId, pr.pr_number, { repo: pr.repo_full_name })
      .then((nextPR) => dispatch({ type: "full-pr-loaded", pr: nextPR }))
      .catch((err) => {
        dispatch({
          type: "full-pr-error",
          message:
            err instanceof Error ? err.message : "Failed to load PR details",
        });
      });
  }, [projectId, pr.pr_number, pr.repo_full_name]);

  useEffect(() => {
    // Defer the fetch to the next tick so we avoid setState-in-effect
    // lint errors (mirrors `issue-list.tsx`).
    const timeoutId = window.setTimeout(() => {
      void fetchFullPR();
    }, 0);
    return () => window.clearTimeout(timeoutId);
  }, [fetchFullPR]);

  useEffect(() => {
    if (loadedTabs[tab]) return;
    const timeoutId = window.setTimeout(() => {
      void fetchComments();
    }, 0);
    return () => window.clearTimeout(timeoutId);
  }, [fetchComments, loadedTabs, tab]);

  const labels = useMemo(() => {
    if (!fullPR?.labels_json) return [];
    try {
      return JSON.parse(fullPR.labels_json) as { name: string; color: string }[];
    } catch {
      return [];
    }
  }, [fullPR]);

  const tabCounts = useMemo(
    () => ({
      issue_comments: pr.comment_count,
      review_comments: pr.review_comment_count,
      reviews: pr.review_count,
    }),
    [pr.comment_count, pr.review_comment_count, pr.review_count]
  );
  const nextCommentCursor = nextCursorByTab[tab];

  return (
    <div
      className={
        isMobile
          ? "fixed inset-0 z-50 flex"
          : "fixed inset-y-0 right-0 z-50 flex"
      }
      data-testid="pr-detail-panel"
      data-mobile={isMobile ? "true" : "false"}
    >
      {!isMobile && (
        <button
          type="button"
          aria-label="Close PR details"
          className="flex-1 bg-black/20"
          onClick={onClose}
          data-testid="pr-detail-backdrop"
        />
      )}

      <div
        className={
          isMobile
            ? "flex h-full w-full flex-col bg-background overflow-y-auto"
            : "w-[560px] bg-background border-l shadow-xl overflow-y-auto"
        }
        data-testid="pr-detail-content"
      >
        <PRDetailHeader
          displayPR={displayPR}
          isMobile={isMobile}
          onClose={onClose}
        />

        <div className="p-4 space-y-4">
          <PRMetaSummary
            displayPR={displayPR}
            fullPR={fullPR}
            fullPRError={fullPRError}
            labels={labels}
          />

          <PRCommentSection
            tab={tab}
            onTabChange={setTab}
            tabCounts={tabCounts}
            comments={comments}
            loadingComments={loadingComments}
            commentsError={commentsError}
            nextCommentCursor={nextCommentCursor}
            onLoadMore={fetchComments}
          />

          <div className="flex gap-2">
            <Button variant="outline" size="sm" asChild>
              <a href={displayPR.url} target="_blank" rel="noopener noreferrer">
                Open in GitHub
              </a>
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// PRDetailHeader — sticky top bar with back/close controls and PR identifier
// ---------------------------------------------------------------------------

interface PRDetailHeaderProps {
  displayPR: GitHubPR | GitHubPRSummary;
  isMobile: boolean;
  onClose: () => void;
}

function PRDetailHeader({ displayPR, isMobile, onClose }: PRDetailHeaderProps) {
  return (
    <div className="flex items-center justify-between border-b px-4 py-3 sticky top-0 bg-background z-10">
      <div className="flex items-center gap-2 min-w-0">
        {isMobile && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Back"
            className="feel-press -ml-2 flex size-11 items-center justify-center rounded-md text-muted-foreground [transition:background-color_150ms_ease-out,color_150ms_ease-out,transform_120ms_cubic-bezier(0.2,0,0,1)] hover:bg-accent hover:text-foreground"
          >
            <ArrowLeft className="size-5" aria-hidden="true" />
          </button>
        )}
        <span className="text-sm text-muted-foreground truncate">
          {displayPR.repo_full_name}
        </span>
        <a
          href={displayPR.url}
          target="_blank"
          rel="noopener noreferrer"
          className="text-sm font-medium feel-tabular hover:underline"
        >
          #{displayPR.pr_number}
        </a>
      </div>
      <div className="flex items-center gap-2">
        <a
          href={displayPR.url}
          target="_blank"
          rel="noopener noreferrer"
          aria-label="Open in GitHub"
          className="feel-press flex size-11 items-center justify-center rounded-md text-muted-foreground [transition:background-color_150ms_ease-out,color_150ms_ease-out,transform_120ms_cubic-bezier(0.2,0,0,1)] hover:bg-accent hover:text-foreground"
        >
          <ExternalLink className="size-4" aria-hidden="true" />
        </a>
        {!isMobile && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="feel-press flex size-10 items-center justify-center rounded-md text-muted-foreground [transition:background-color_150ms_ease-out,color_150ms_ease-out,transform_120ms_cubic-bezier(0.2,0,0,1)] hover:bg-accent hover:text-foreground"
          >
            <X className="size-4" aria-hidden="true" />
          </button>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// PRMetaSummary — title, state/draft badges, branch, author, stats, labels,
//                 and the PR body (rendered via Streamdown)
// ---------------------------------------------------------------------------

interface PRMetaSummaryProps {
  displayPR: GitHubPR | GitHubPRSummary;
  fullPR: GitHubPR | null;
  fullPRError: string | null;
  labels: { name: string; color: string }[];
}

function PRMetaSummary({ displayPR, fullPR, fullPRError, labels }: PRMetaSummaryProps) {
  return (
    <>
      <div className="space-y-2">
        <h2 className="text-lg font-semibold">{displayPR.title}</h2>
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs ${STATE_BADGE[displayPR.state]}`}
          >
            {displayPR.state}
          </span>
          {displayPR.draft && (
            <span className="inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] uppercase tracking-wide text-muted-foreground">
              Draft
            </span>
          )}
          <span className="text-xs text-muted-foreground">
            <code className="rounded bg-muted px-1 py-0.5">
              {displayPR.head_branch}
            </code>
            <span className="mx-1">→</span>
            <code className="rounded bg-muted px-1 py-0.5">
              {displayPR.base_branch}
            </code>
          </span>
        </div>

        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <Avatar className="size-5 feel-image-outline">
            {displayPR.author_avatar_url ? (
              <AvatarImage src={displayPR.author_avatar_url} alt="" />
            ) : null}
            <AvatarFallback className="text-[9px]">
              {displayPR.author_login.slice(0, 2).toUpperCase()}
            </AvatarFallback>
          </Avatar>
          <span>{displayPR.author_login}</span>
          {displayPR.updated_at_remote && (
            <span>· updated {formatTimeAgo(displayPR.updated_at_remote)}</span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
          <span className="feel-tabular">
            <span className="text-surface-success-foreground">+{displayPR.additions}</span>{" "}
            <span className="text-surface-error-foreground">-{displayPR.deletions}</span>
          </span>
          <span className="feel-tabular">
            {displayPR.changed_files} file{displayPR.changed_files === 1 ? "" : "s"}
          </span>
        </div>

        {labels.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {labels.map((label) => (
              <span
                key={label.name}
                className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium"
                style={{
                  backgroundColor: label.color
                    ? `#${label.color}20`
                    : undefined,
                  color: label.color ? `#${label.color}` : undefined,
                }}
              >
                {label.name}
              </span>
            ))}
          </div>
        )}
      </div>

      {fullPR?.body && (
        <div className="rounded-md border p-3">
          <div className="prose prose-sm dark:prose-invert max-w-none">
            <Streamdown plugins={STREAMDOWN_PLUGINS}>
              {fullPR.body}
            </Streamdown>
          </div>
        </div>
      )}

      {fullPRError && (
        <p className="text-sm text-destructive">{fullPRError}</p>
      )}
    </>
  );
}

// ---------------------------------------------------------------------------
// PRCommentSection — tab bar + comment/review list + load-more button
// ---------------------------------------------------------------------------

interface PRCommentSectionProps {
  tab: CommentTab;
  onTabChange: (tab: CommentTab) => void;
  tabCounts: Record<CommentTab, number>;
  comments: GitHubPRCommentsResponse;
  loadingComments: boolean;
  commentsError: string | null;
  nextCommentCursor: string | null;
  onLoadMore: (cursor: string) => void;
}

function PRCommentSection({
  tab,
  onTabChange,
  tabCounts,
  comments,
  loadingComments,
  commentsError,
  nextCommentCursor,
  onLoadMore,
}: PRCommentSectionProps) {
  return (
    <div className="space-y-2">
      <div className="flex gap-1 border-b">
        <TabButton
          active={tab === "issue_comments"}
          onClick={() => onTabChange("issue_comments")}
          label="Comments"
          count={tabCounts.issue_comments}
        />
        <TabButton
          active={tab === "review_comments"}
          onClick={() => onTabChange("review_comments")}
          label="Review comments"
          count={tabCounts.review_comments}
        />
        <TabButton
          active={tab === "reviews"}
          onClick={() => onTabChange("reviews")}
          label="Reviews"
          count={tabCounts.reviews}
        />
      </div>

      {loadingComments ? (
        <div className="flex items-center justify-center py-8">
          <div className="size-6 animate-spin rounded-full border-4 border-primary border-t-transparent" />
        </div>
      ) : commentsError ? (
        <p className="py-4 text-sm text-destructive">{commentsError}</p>
      ) : (
        <div className="space-y-3">
          {tab === "issue_comments" &&
            renderCommentList(comments.issue_comments)}
          {tab === "review_comments" &&
            renderCommentList(comments.review_comments)}
          {tab === "reviews" && renderReviewList(comments.reviews)}
          {nextCommentCursor && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => onLoadMore(nextCommentCursor)}
              disabled={loadingComments}
            >
              Load more
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// TabButton
// ---------------------------------------------------------------------------

interface TabButtonProps {
  active: boolean;
  onClick: () => void;
  label: string;
  count: number;
}

function TabButton({ active, onClick, label, count }: TabButtonProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={`feel-press -mb-px inline-flex min-h-10 items-center border-b-2 px-3 py-2 text-xs font-medium [transition:color_150ms_ease-out,border-color_150ms_ease-out,transform_120ms_cubic-bezier(0.2,0,0,1)] ${
        active
          ? "border-primary text-foreground"
          : "border-transparent text-muted-foreground hover:text-foreground"
      }`}
    >
      {label}{" "}
      <span className="ml-1 text-muted-foreground feel-tabular">
        ({count})
      </span>
    </button>
  );
}

function renderCommentList(items: GitHubPRComment[]) {
  if (items.length === 0) {
    return <p className="py-4 text-sm text-muted-foreground">No comments.</p>;
  }
  return items.map((c) => <CommentCard key={c.id} comment={c} />);
}

function renderReviewList(items: GitHubPRReview[]) {
  if (items.length === 0) {
    return <p className="py-4 text-sm text-muted-foreground">No reviews.</p>;
  }
  return items.map((r) => <ReviewCard key={r.id} review={r} />);
}

function CommentCard({ comment }: { comment: GitHubPRComment }) {
  return (
    <div className="rounded-md border p-3">
      <div className="mb-2 flex items-center gap-2 text-xs text-muted-foreground">
        <Avatar className="size-5 feel-image-outline">
          {comment.author_avatar_url ? (
            <AvatarImage src={comment.author_avatar_url} alt="" />
          ) : null}
          <AvatarFallback className="text-[9px]">
            {comment.author_login.slice(0, 2).toUpperCase()}
          </AvatarFallback>
        </Avatar>
        <a
          href={comment.url}
          target="_blank"
          rel="noopener noreferrer"
          className="font-medium text-foreground hover:underline"
        >
          {comment.author_login}
        </a>
        {comment.created_at_remote && (
          <span>· {formatTimeAgo(comment.created_at_remote)}</span>
        )}
      </div>

      {comment.kind === "review_comment" && comment.path && (
        <div className="mb-2 text-xs text-muted-foreground">
          <code className="rounded bg-muted px-1 py-0.5">{comment.path}</code>
        </div>
      )}
      {comment.kind === "review_comment" && comment.diff_hunk && (
        <pre className="mb-2 overflow-x-auto rounded bg-muted p-2 text-[11px] leading-snug">
          <code>{comment.diff_hunk}</code>
        </pre>
      )}

      <div className="prose prose-sm dark:prose-invert max-w-none">
        <Streamdown plugins={STREAMDOWN_PLUGINS}>
          {comment.body}
        </Streamdown>
      </div>
    </div>
  );
}

function ReviewCard({ review }: { review: GitHubPRReview }) {
  return (
    <div className="rounded-md border p-3">
      <div className="mb-2 flex items-center gap-2 text-xs text-muted-foreground">
        <Avatar className="size-5 feel-image-outline">
          {review.author_avatar_url ? (
            <AvatarImage src={review.author_avatar_url} alt="" />
          ) : null}
          <AvatarFallback className="text-[9px]">
            {review.author_login.slice(0, 2).toUpperCase()}
          </AvatarFallback>
        </Avatar>
        <a
          href={review.url}
          target="_blank"
          rel="noopener noreferrer"
          className="font-medium text-foreground hover:underline"
        >
          {review.author_login}
        </a>
        <span
          className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] uppercase tracking-wide ${REVIEW_STATE_BADGE[review.state]}`}
        >
          {review.state.replace("_", " ")}
        </span>
        {review.created_at_remote && (
          <span>· {formatTimeAgo(review.created_at_remote)}</span>
        )}
      </div>

      {review.body ? (
        <div className="prose prose-sm dark:prose-invert max-w-none">
          <Streamdown plugins={STREAMDOWN_PLUGINS}>
            {review.body}
          </Streamdown>
        </div>
      ) : (
        <p className="text-xs italic text-muted-foreground">
          No review body, state only.
        </p>
      )}
    </div>
  );
}
