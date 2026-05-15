"use client";

import { useMemo, useState } from "react";
import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";
import {
  ChevronDown,
  ChevronRight,
  CircleSlash,
  EyeOff,
  ExternalLink,
  History,
} from "lucide-react";

import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { formatTimeAgo } from "@/lib/utils/time";
import type {
  PRCommentThread,
  PRInlineComment,
  PRReactions,
} from "@/lib/api/pr-diff";

interface PrCommentThreadProps {
  thread: PRCommentThread;
}

/**
 * Renders a single GitHub review thread (root + replies) inline on the diff.
 *
 * Lives in the `@pierre/diffs` annotation slot — outside the library's
 * Shadow DOM — so Tailwind classes do reach the markup. The component is
 * intentionally compact: avatar + author + timestamp + markdown body, with
 * indented replies under the root.
 *
 * Three special states surface as pills:
 *   - resolved  → collapsed by default, "Resolved" pill, expand toggle
 *   - outdated  → "Outdated" pill, tooltip explains the anchor moved
 *   - minimized → per-comment stub with `minimized_reason`, "Show" toggle
 *
 * All three are read-only in Phase 5; Phase 7 adds write actions.
 */
export function PrCommentThread({ thread }: PrCommentThreadProps) {
  // Resolved threads collapse by default — surface the resolution status
  // without forcing the reader to scroll through every paragraph.
  const [expanded, setExpanded] = useState(!thread.resolved);

  const summary = useMemo(() => {
    const count = thread.comments.length;
    const root = thread.comments[0];
    const firstLine = root.body.split("\n").find((l) => l.trim().length > 0) ?? "";
    const trimmed = firstLine.replace(/^#+\s*/, "").slice(0, 120);
    return { count, preview: trimmed };
  }, [thread]);

  return (
    <div
      id={`pr-comment-thread-${thread.rootId}`}
      data-testid={`pr-comment-thread-${thread.rootId}`}
      data-resolved={thread.resolved || undefined}
      data-outdated={thread.outdated || undefined}
      className={cn(
        "my-2 rounded-md border bg-card text-card-foreground shadow-sm",
        thread.resolved && "border-muted-foreground/20 bg-muted/40",
        thread.outdated && "border-amber-500/40"
      )}
    >
      <header className="flex flex-wrap items-center gap-2 border-b px-3 py-1.5 text-xs">
        <Button
          type="button"
          variant="ghost"
          size="xs"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          aria-controls={`pr-thread-body-${thread.rootId}`}
          className="-ml-1.5 size-6 p-0"
        >
          {expanded ? (
            <ChevronDown className="size-3.5" aria-hidden />
          ) : (
            <ChevronRight className="size-3.5" aria-hidden />
          )}
          <span className="sr-only">
            {expanded ? "Collapse thread" : "Expand thread"}
          </span>
        </Button>
        <span className="font-medium">
          {summary.count} {summary.count === 1 ? "comment" : "comments"}
        </span>
        {thread.resolved ? (
          <Badge
            variant="outline"
            className="border-emerald-500/50 bg-emerald-500/10 text-[10px] text-emerald-700 dark:text-emerald-300"
          >
            Resolved
          </Badge>
        ) : null}
        {thread.outdated ? (
          <TooltipProvider delayDuration={150}>
            <Tooltip>
              <TooltipTrigger asChild>
                <Badge
                  variant="outline"
                  className="border-amber-500/50 bg-amber-500/10 text-[10px] text-amber-700 dark:text-amber-300"
                >
                  <History className="mr-0.5 size-3" aria-hidden />
                  Outdated
                </Badge>
              </TooltipTrigger>
              <TooltipContent>
                {thread.originalLine != null
                  ? `Originally on line ${thread.originalLine}; the diff has moved since.`
                  : "This comment is outdated; the diff has moved since."}
              </TooltipContent>
            </Tooltip>
          </TooltipProvider>
        ) : null}
        {!expanded && summary.preview ? (
          <span className="truncate text-muted-foreground" title={summary.preview}>
            — {summary.preview}
          </span>
        ) : null}
      </header>

      {expanded ? (
        <div
          id={`pr-thread-body-${thread.rootId}`}
          className="divide-y divide-border/60"
        >
          {thread.comments.map((c, idx) => (
            <CommentRow
              key={c.id}
              comment={c}
              isReply={idx > 0}
              threadResolvedBy={thread.resolvedBy}
            />
          ))}
        </div>
      ) : null}
    </div>
  );
}

interface CommentRowProps {
  comment: PRInlineComment;
  isReply: boolean;
  threadResolvedBy: { login: string } | null;
}

function CommentRow({ comment, isReply, threadResolvedBy }: CommentRowProps) {
  const minimized = comment.minimized === true;
  return (
    <article
      className={cn(
        "px-3 py-2 text-sm",
        isReply && "border-l-2 border-muted bg-muted/20 pl-5"
      )}
    >
      <CommentHeader comment={comment} resolvedBy={threadResolvedBy} />
      {minimized ? (
        <MinimizedBody comment={comment} />
      ) : (
        <CommentBody body={comment.body} />
      )}
      <CommentFooter comment={comment} />
    </article>
  );
}

function CommentHeader({
  comment,
  resolvedBy,
}: {
  comment: PRInlineComment;
  resolvedBy: { login: string } | null;
}) {
  const isBot = comment.author?.type === "Bot";
  const login = comment.author?.login ?? "unknown";
  const isAnonymousResolver = resolvedBy === null;
  const avatarUrl =
    comment.author?.avatar_url ||
    (login !== "unknown" ? `https://github.com/${login}.png?size=40` : undefined);

  return (
    <div className="mb-1 flex items-center gap-2">
      <Avatar className="size-5">
        {avatarUrl ? <AvatarImage src={avatarUrl} alt="" /> : null}
        <AvatarFallback className="text-[9px]">
          {login.slice(0, 2).toUpperCase()}
        </AvatarFallback>
      </Avatar>
      <span className="text-xs font-medium">{login.replace(/\[bot\]$/, "")}</span>
      {isBot ? (
        <Badge
          variant="outline"
          className="border-muted-foreground/30 px-1 py-0 text-[9px] uppercase tracking-wide text-muted-foreground"
        >
          bot
        </Badge>
      ) : null}
      <time
        dateTime={comment.created_at}
        title={comment.created_at}
        className="text-[11px] text-muted-foreground"
      >
        {formatTimeAgo(comment.created_at)}
      </time>
      {isAnonymousResolver && comment === comment ? null : null}
    </div>
  );
}

function CommentBody({ body }: { body: string }) {
  // The chat UI also uses Streamdown for markdown — keeps tokenization,
  // table, and code-block parity with the rest of the app. Disable the
  // streaming animation since these comments are static.
  return (
    <div className="prose prose-sm dark:prose-invert max-w-none text-sm [&_h1]:text-base [&_h2]:text-sm [&_h3]:text-sm [&_pre]:rounded [&_pre]:bg-muted [&_pre]:p-2 [&_code]:text-[11px]">
      <Streamdown plugins={{ code }} isAnimating={false}>
        {body}
      </Streamdown>
    </div>
  );
}

function MinimizedBody({ comment }: { comment: PRInlineComment }) {
  const [revealed, setRevealed] = useState(false);
  const reason = formatMinimizedReason(comment.minimized_reason);
  if (revealed) {
    return (
      <>
        <div className="mb-1 flex items-center gap-1 text-[11px] text-muted-foreground">
          <EyeOff className="size-3" aria-hidden />
          Hidden — {reason}.
          <button
            type="button"
            onClick={() => setRevealed(false)}
            className="underline-offset-2 hover:underline"
          >
            Hide again
          </button>
        </div>
        <CommentBody body={comment.body} />
      </>
    );
  }
  return (
    <div className="flex items-center gap-2 rounded border border-dashed border-muted-foreground/30 bg-muted/30 px-2 py-1.5 text-[11px] text-muted-foreground">
      <CircleSlash className="size-3" aria-hidden />
      <span>Hidden — {reason}.</span>
      <button
        type="button"
        onClick={() => setRevealed(true)}
        className="font-medium text-foreground underline-offset-2 hover:underline"
      >
        Show
      </button>
    </div>
  );
}

function CommentFooter({ comment }: { comment: PRInlineComment }) {
  const reactionEntries = useMemo(
    () => collectNonZeroReactions(comment.reactions),
    [comment.reactions]
  );
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
      {reactionEntries.length > 0 ? (
        <ul className="flex flex-wrap items-center gap-1" aria-label="Reactions">
          {reactionEntries.map(([key, count]) => (
            <li
              key={key}
              className="inline-flex items-center gap-1 rounded-full bg-muted px-1.5 py-0.5"
            >
              <span aria-hidden>{REACTION_EMOJI[key]}</span>
              <span className="tabular-nums">{count}</span>
            </li>
          ))}
        </ul>
      ) : null}
      <a
        href={comment.html_url}
        target="_blank"
        rel="noreferrer"
        className="ml-auto inline-flex items-center gap-1 text-[11px] hover:text-foreground hover:underline"
      >
        View on GitHub
        <ExternalLink className="size-3" aria-hidden />
      </a>
    </div>
  );
}

// --- helpers ---------------------------------------------------------------

const REACTION_EMOJI: Record<keyof Omit<PRReactions, "total_count">, string> = {
  "+1": "👍",
  "-1": "👎",
  laugh: "😄",
  hooray: "🎉",
  confused: "😕",
  heart: "❤️",
  rocket: "🚀",
  eyes: "👀",
};

function collectNonZeroReactions(
  reactions: PRReactions
): Array<[keyof typeof REACTION_EMOJI, number]> {
  const keys: Array<keyof typeof REACTION_EMOJI> = [
    "+1",
    "-1",
    "laugh",
    "hooray",
    "confused",
    "heart",
    "rocket",
    "eyes",
  ];
  const out: Array<[keyof typeof REACTION_EMOJI, number]> = [];
  for (const k of keys) {
    const n = reactions?.[k] ?? 0;
    if (n > 0) out.push([k, n]);
  }
  return out;
}

function formatMinimizedReason(reason: string | null): string {
  if (!reason) return "hidden";
  switch (reason.toUpperCase()) {
    case "OUTDATED":
      return "outdated";
    case "OFF_TOPIC":
      return "off-topic";
    case "RESOLVED":
      return "resolved";
    case "DUPLICATE":
      return "duplicate";
    case "SPAM":
      return "spam";
    case "ABUSE":
      return "abuse";
    default:
      return reason.toLowerCase().replace(/_/g, " ");
  }
}
