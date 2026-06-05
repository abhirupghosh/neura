"use client";

import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";
import {
  Check,
  CircleSlash,
  ExternalLink,
  MessageSquare,
  PauseCircle,
  X,
} from "lucide-react";

import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { formatTimeAgo } from "@/lib/utils/time";
import type { PRReview, PRReviewState } from "@/lib/api/pr-diff";
import type { PRReviewInlineSummary } from "@/lib/pr-conversation";

interface PrReviewCardProps {
  review: PRReview;
  inlineCommentSummary: PRReviewInlineSummary;
  /**
   * Root id of the first inline thread this review owns (resolved by
   * `buildConversationFeed`). When non-null, the "Jump to first finding"
   * button scrolls the diff to `#pr-comment-thread-{firstFindingThreadId}`.
   */
  firstFindingThreadId?: number | null;
}

/**
 * Renders a PR review submission in the Conversation panel.
 *
 * The "empty COMMENTED wrapper" case (review with no body whose only signal
 * is inline findings) never reaches this component — `buildConversationFeed`
 * suppresses it. Every review that lands here carries either a non-empty
 * body or a state that itself is the signal (APPROVED / CHANGES_REQUESTED
 * / DISMISSED / PENDING).
 */
export function PrReviewCard({
  review,
  inlineCommentSummary,
  firstFindingThreadId,
}: PrReviewCardProps) {
  const style = STATE_STYLES[review.state] ?? STATE_STYLES.COMMENTED;
  const StateIcon = style.icon;
  const dismissed = review.state === "DISMISSED";

  const onJumpToFirstFinding = () => {
    if (firstFindingThreadId == null || typeof document === "undefined") return;
    const target = document.getElementById(
      `pr-comment-thread-${firstFindingThreadId}`
    );
    target?.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  return (
    <article
      data-testid={`pr-review-card-${review.id}`}
      data-state={review.state}
      className={cn(
        "rounded-md border shadow-sm",
        style.borderClass,
        style.containerClass
      )}
    >
      <Header review={review} style={style} StateIcon={StateIcon} dismissed={dismissed} />
      {review.body.trim().length > 0 ? (
        <div className="px-3 py-2 text-sm">
          <div
            className={cn(
              "prose prose-sm dark:prose-invert max-w-none text-sm [&_h1]:text-base [&_h2]:text-sm [&_h3]:text-sm [&_pre]:rounded [&_pre]:bg-muted [&_pre]:p-2 [&_code]:text-[11px]",
              dismissed && "text-muted-foreground line-through decoration-muted-foreground/40"
            )}
          >
            <Streamdown plugins={{ code }} isAnimating={false}>
              {review.body}
            </Streamdown>
          </div>
        </div>
      ) : null}
      <Footer
        review={review}
        inlineCommentSummary={inlineCommentSummary}
        onJumpToFirstFinding={onJumpToFirstFinding}
        canJump={firstFindingThreadId != null}
      />
    </article>
  );
}

interface StateStyle {
  label: string;
  verb: string;
  icon: typeof Check;
  /** Tailwind classes for the pill badge. */
  pillClass: string;
  /** Tailwind classes for the outer border. */
  borderClass: string;
  /** Tailwind classes for the outer container (background, etc.). */
  containerClass: string;
}

const STATE_STYLES: Record<PRReviewState, StateStyle> = {
  APPROVED: {
    label: "Approved",
    verb: "approved",
    icon: Check,
    pillClass:
      "border-surface-success-border bg-surface-success text-surface-success-foreground",
    borderClass: "border-surface-success-border",
    containerClass: "bg-card text-card-foreground",
  },
  CHANGES_REQUESTED: {
    label: "Changes requested",
    verb: "requested changes",
    icon: X,
    pillClass:
      "border-surface-error-border bg-surface-error text-surface-error-foreground",
    borderClass: "border-surface-error-border",
    containerClass: "bg-card text-card-foreground",
  },
  COMMENTED: {
    label: "Commented",
    verb: "commented",
    icon: MessageSquare,
    pillClass:
      "border-muted-foreground/30 bg-muted text-muted-foreground",
    borderClass: "border-border",
    containerClass: "bg-card text-card-foreground",
  },
  DISMISSED: {
    label: "Dismissed",
    verb: "dismissed review",
    icon: CircleSlash,
    pillClass:
      "border-muted-foreground/30 bg-muted text-muted-foreground",
    borderClass: "border-muted-foreground/20",
    containerClass: "bg-muted/40 text-muted-foreground",
  },
  PENDING: {
    label: "Pending",
    verb: "started a review",
    icon: PauseCircle,
    pillClass:
      "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
    borderClass: "border-surface-warning-border",
    containerClass: "bg-card text-card-foreground",
  },
};

function Header({
  review,
  style,
  StateIcon,
  dismissed,
}: {
  review: PRReview;
  style: StateStyle;
  StateIcon: typeof Check;
  dismissed: boolean;
}) {
  const login = review.author?.login ?? "unknown";
  const isBot = review.author?.type === "Bot";
  const avatarUrl =
    review.author?.avatar_url ||
    (login !== "unknown" ? `https://github.com/${login}.png?size=40` : undefined);

  return (
    <div className="flex flex-wrap items-center gap-2 border-b px-3 py-1.5 text-xs">
      <Avatar className="size-5">
        {avatarUrl ? <AvatarImage src={avatarUrl} alt="" /> : null}
        <AvatarFallback className="text-[9px]">
          {login.slice(0, 2).toUpperCase()}
        </AvatarFallback>
      </Avatar>
      <span className={cn("font-medium", dismissed && "line-through")}>
        {login.replace(/\[bot\]$/, "")}
      </span>
      {isBot ? (
        <Badge
          variant="outline"
          className="border-muted-foreground/30 px-1 py-0 text-[9px] uppercase tracking-wide text-muted-foreground"
        >
          bot
        </Badge>
      ) : null}
      <span className="text-muted-foreground">{style.verb}</span>
      <Badge
        variant="outline"
        className={cn("inline-flex items-center gap-1 text-[10px]", style.pillClass)}
      >
        <StateIcon className="size-3" aria-hidden />
        {style.label}
      </Badge>
      <time
        dateTime={review.submitted_at}
        title={review.submitted_at}
        className="text-[11px] text-muted-foreground"
      >
        {formatTimeAgo(review.submitted_at)}
      </time>
    </div>
  );
}

function Footer({
  review,
  inlineCommentSummary,
  onJumpToFirstFinding,
  canJump,
}: {
  review: PRReview;
  inlineCommentSummary: PRReviewInlineSummary;
  onJumpToFirstFinding: () => void;
  canJump: boolean;
}) {
  const { total, resolved, outdated } = inlineCommentSummary;
  const hasFindings = total > 0;
  return (
    <div className="flex flex-wrap items-center gap-2 border-t px-3 py-1.5 text-[11px] text-muted-foreground">
      {hasFindings ? (
        <>
          <span>
            Linked {total} inline {total === 1 ? "finding" : "findings"}
            {resolved > 0 ? ` · ${resolved} resolved` : ""}
            {outdated > 0 ? ` · ${outdated} outdated` : ""}
          </span>
          {canJump ? (
            <Button
              type="button"
              variant="ghost"
              size="xs"
              onClick={onJumpToFirstFinding}
              className="h-6 px-1.5 text-[11px]"
            >
              Jump to first finding
            </Button>
          ) : null}
        </>
      ) : null}
      <a
        href={review.html_url}
        target="_blank"
        rel="noreferrer"
        className="ml-auto inline-flex items-center gap-1 hover:text-foreground hover:underline"
      >
        View on GitHub
        <ExternalLink className="size-3" aria-hidden />
      </a>
    </div>
  );
}
