"use client";

import { useMemo } from "react";
import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";
import { ExternalLink } from "lucide-react";

import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import { formatTimeAgo } from "@/lib/utils/time";
import type { PRConversationComment, PRReactions } from "@/lib/api/pr-diff";

import { MinimizedStub } from "../comments/minimized-stub";

interface PrConversationCommentCardProps {
  comment: PRConversationComment;
}

/**
 * Renders a single PR-level issue comment in the Conversation panel.
 *
 * Markdown is rendered through Streamdown for parity with the chat and inline
 * comment renderers. Minimized comments collapse to a `<MinimizedStub>` (the
 * same component as the inline thread).
 */
export function PrConversationCommentCard({ comment }: PrConversationCommentCardProps) {
  const minimized = comment.minimized === true;
  const pending = comment.pending === true;
  return (
    <article
      data-testid={`pr-conversation-comment-${comment.id}`}
      data-minimized={minimized || undefined}
      data-pending={pending || undefined}
      className={cn(
        "rounded-md border bg-card text-card-foreground shadow-sm",
        minimized && "border-muted-foreground/20 bg-muted/40",
        pending && "opacity-60"
      )}
    >
      <Header comment={comment} pending={pending} />
      <div className="px-3 py-2 text-sm">
        {minimized ? (
          <MinimizedStub reason={comment.minimized_reason}>
            <Body body={comment.body} />
          </MinimizedStub>
        ) : (
          <Body body={comment.body} />
        )}
        {pending ? (
          <p className="mt-1 text-[11px] text-muted-foreground">Posting…</p>
        ) : (
          <Footer comment={comment} />
        )}
      </div>
    </article>
  );
}

function Header({
  comment,
  pending = false,
}: {
  comment: PRConversationComment;
  pending?: boolean;
}) {
  const isBot = comment.author?.type === "Bot";
  const login = comment.author?.login ?? "unknown";
  const avatarUrl =
    comment.author?.avatar_url ||
    (login !== "unknown" ? `https://github.com/${login}.png?size=40` : undefined);

  return (
    <div className="flex items-center gap-2 border-b px-3 py-1.5 text-xs">
      <Avatar className="size-5">
        {avatarUrl ? <AvatarImage src={avatarUrl} alt="" /> : null}
        <AvatarFallback className="text-[9px]">
          {login.slice(0, 2).toUpperCase()}
        </AvatarFallback>
      </Avatar>
      <span className="font-medium">{login.replace(/\[bot\]$/, "")}</span>
      {isBot ? (
        <Badge
          variant="outline"
          className="border-muted-foreground/30 px-1 py-0 text-[9px] uppercase tracking-wide text-muted-foreground"
        >
          bot
        </Badge>
      ) : null}
      <span className="text-muted-foreground">commented</span>
      <time
        dateTime={comment.created_at}
        title={comment.created_at}
        className="text-[11px] text-muted-foreground"
      >
        {formatTimeAgo(comment.created_at)}
      </time>
      {pending ? (
        <span
          className="ml-1 text-[10px] text-muted-foreground"
          aria-live="polite"
        >
          · Posting…
        </span>
      ) : null}
    </div>
  );
}

function Body({ body }: { body: string }) {
  return (
    <div className="prose prose-sm dark:prose-invert max-w-none text-sm [&_h1]:text-base [&_h2]:text-sm [&_h3]:text-sm [&_pre]:rounded [&_pre]:bg-muted [&_pre]:p-2 [&_code]:text-[11px]">
      <Streamdown plugins={{ code }} isAnimating={false}>
        {body}
      </Streamdown>
    </div>
  );
}

function Footer({ comment }: { comment: PRConversationComment }) {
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
        className="ml-auto inline-flex items-center gap-1 hover:text-foreground hover:underline"
      >
        View on GitHub
        <ExternalLink className="size-3" aria-hidden />
      </a>
    </div>
  );
}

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
