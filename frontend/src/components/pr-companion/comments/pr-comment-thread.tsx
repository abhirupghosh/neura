"use client";

import { useCallback, useMemo, useState } from "react";
import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";
import {
  ChevronDown,
  ChevronRight,
  CircleSlash,
  EyeOff,
  ExternalLink,
  History,
  Loader2,
  MessageSquareReply,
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
import { stripEmptyFencedCodeBlocks } from "@/lib/pr-patch-helpers";
import { postPRComment } from "@/lib/api/pr-diff";
import type {
  PRCommentThread,
  PRInlineComment,
  PRReactions,
} from "@/lib/api/pr-diff";

import { PRCommentComposer } from "./pr-comment-composer";
import {
  handleWriteError,
  insertInlineComment,
  replaceInlineComment,
} from "./pr-write-cache";
import { usePRWriteContext } from "./pr-write-context";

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
        thread.outdated && "border-surface-warning-border"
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
            className="border-surface-success-border bg-surface-success text-[10px] text-surface-success-foreground"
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
                  className="border-surface-warning-border bg-surface-warning text-[10px] text-surface-warning-foreground"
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
            : {summary.preview}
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
          {!thread.pending ? <ReplyForm thread={thread} /> : null}
        </div>
      ) : null}
    </div>
  );
}

/**
 * Inline reply box under the thread. Hidden while the root thread is
 * still pending (Phase 7b) because GitHub has no comment id to reply to
 * yet. Optimistically appends a synthetic reply to the cache so the user
 * sees their text immediately.
 */
function ReplyForm({ thread }: { thread: PRCommentThread }) {
  const ctx = usePRWriteContext();
  const [open, setOpen] = useState(false);

  const handleSubmit = useCallback(
    async (body: string) => {
      const synthetic = buildSyntheticReply({
        body,
        root: thread.comments[0],
        viewer: ctx.viewer ?? null,
      });

      await ctx.mutateComments((prev) => insertInlineComment(prev, synthetic));
      try {
        const real = await postPRComment(ctx.owner, ctx.repo, ctx.number, {
          kind: "reply",
          body,
          in_reply_to: thread.rootId,
        });
        await ctx.mutateComments((prev) =>
          replaceInlineComment(prev, synthetic.id, real),
        );
        ctx.notify({ message: "Reply posted", tone: "success" });
        setOpen(false);
      } catch (err) {
        await ctx.mutateComments((prev) =>
          replaceInlineComment(prev, synthetic.id, null),
        );
        await handleWriteError(err, ctx);
        throw err;
      }
    },
    [ctx, thread.comments, thread.rootId],
  );

  if (!open) {
    return (
      <div className="px-3 py-1.5">
        <Button
          type="button"
          variant="ghost"
          size="xs"
          onClick={() => setOpen(true)}
          className="-ml-1.5 gap-1.5 text-xs text-muted-foreground hover:text-foreground"
          data-testid={`pr-thread-reply-toggle-${thread.rootId}`}
        >
          <MessageSquareReply className="size-3" aria-hidden />
          Reply
        </Button>
      </div>
    );
  }

  return (
    <div className="border-l-2 border-muted bg-muted/20 px-3 py-2 pl-5">
      <PRCommentComposer
        autoFocus
        compact
        placeholder="Write a reply…"
        submitLabel="Reply"
        onSubmit={handleSubmit}
        onCancel={() => setOpen(false)}
        data-testid={`pr-thread-reply-composer-${thread.rootId}`}
      />
    </div>
  );
}

/**
 * Build a synthetic reply that satisfies `PRInlineComment` so the cache
 * insert + groupCommentsIntoThreads path doesn't need a special case.
 * Reuses the root's path/line/side so the reply sticks to the same
 * thread bucket until the real response lands.
 */
let syntheticReplyCounter = -1_000_000;
function buildSyntheticReply(args: {
  body: string;
  root: PRInlineComment;
  viewer: { login: string; avatar_url?: string } | null;
}): PRInlineComment {
  const id = syntheticReplyCounter;
  syntheticReplyCounter -= 1;
  const nowIso = new Date().toISOString();
  const login = args.viewer?.login ?? "you";
  return {
    id,
    node_id: `synthetic-reply:${id}`,
    review_id: null,
    thread_id: args.root.thread_id,
    in_reply_to_id: args.root.id,
    path: args.root.path,
    line: args.root.line,
    original_line: args.root.original_line,
    side: args.root.side,
    start_line: null,
    start_side: null,
    diff_hunk: args.root.diff_hunk,
    commit_id: "",
    original_commit_id: "",
    subject_type: args.root.subject_type,
    body: args.body,
    author: {
      login,
      type: "User",
      id: 0,
      ...(args.viewer?.avatar_url ? { avatar_url: args.viewer.avatar_url } : {}),
    },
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
    resolved: null,
    resolved_by: null,
    outdated: null,
    collapsed: null,
    minimized: null,
    minimized_reason: null,
    pending: true,
  };
}

interface CommentRowProps {
  comment: PRInlineComment;
  isReply: boolean;
  threadResolvedBy: { login: string } | null;
}

function CommentRow({ comment, isReply, threadResolvedBy }: CommentRowProps) {
  const minimized = comment.minimized === true;
  const pending = comment.pending === true;
  return (
    <article
      data-pending={pending || undefined}
      data-testid={pending ? `pr-comment-pending-${comment.id}` : undefined}
      className={cn(
        "px-3 py-2 text-sm",
        isReply && "border-l-2 border-muted bg-muted/20 pl-5",
        pending && "opacity-60",
      )}
    >
      <CommentHeader comment={comment} resolvedBy={threadResolvedBy} pending={pending} />
      {minimized ? (
        <MinimizedBody comment={comment} />
      ) : (
        <CommentBody body={comment.body} />
      )}
      {pending ? null : <CommentFooter comment={comment} />}
    </article>
  );
}

function CommentHeader({
  comment,
  resolvedBy,
  pending = false,
}: {
  comment: PRInlineComment;
  resolvedBy: { login: string } | null;
  pending?: boolean;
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
      {pending ? (
        <span
          className="ml-1 inline-flex items-center gap-1 text-[10px] text-muted-foreground"
          aria-live="polite"
        >
          <Loader2 className="size-3 animate-spin" aria-hidden />
          Posting…
        </span>
      ) : null}
      {isAnonymousResolver && comment === comment ? null : null}
    </div>
  );
}

function CommentBody({ body }: { body: string }) {
  // The chat UI also uses Streamdown for markdown — keeps tokenization,
  // table, and code-block parity with the rest of the app. Disable the
  // streaming animation since these comments are static.
  //
  // Some bots (notably Devin Review) emit empty ```suggestion fences as
  // placeholders even when there's no replacement. Streamdown renders
  // those as a tall grey ghost box — we filter them out client-side so
  // the comment body stays compact.
  const cleaned = useMemo(() => stripEmptyFencedCodeBlocks(body), [body]);
  return (
    <div className="prose prose-sm dark:prose-invert max-w-none text-sm [&_h1]:text-base [&_h2]:text-sm [&_h3]:text-sm [&_pre]:rounded [&_pre]:bg-muted [&_pre]:p-2 [&_code]:text-[11px]">
      <Streamdown plugins={{ code }} isAnimating={false}>
        {cleaned}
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
          Hidden: {reason}.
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
      <span>Hidden: {reason}.</span>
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
