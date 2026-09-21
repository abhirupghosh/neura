"use client";

/**
 * The message that opened a turn.
 *
 * Not a chat bubble: a transcript is read top to bottom by someone auditing
 * work, so the prompt is a marked passage rather than a speech balloon — an
 * accent rule on the left, a quiet tint, and the text exactly as it was
 * typed. Prompt text is never markdown-processed (the same rule chat's
 * MessageBubble follows for user messages): a transcript has to show what
 * was sent, backticks and asterisks included.
 *
 * Harness-injected prompts — hook output, system reminders, command
 * expansions — are labelled and clamped. Nobody typed them, and left at full
 * height they are usually longer than the turn they opened.
 */

import { useId, useState, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { formatRelative } from "@/lib/format-relative";
import { cn } from "@/lib/utils";

import type { ConversationTurn } from "./model";

export function PromptCard({ turn, query }: { turn: ConversationTurn; query?: string }) {
  const [expanded, setExpanded] = useState(false);
  const bodyId = useId();
  const prompt = turn.prompt;
  if (!prompt) return null;

  const injected = prompt.injected;
  const occurredAt = prompt.occurredAt ? new Date(prompt.occurredAt) : null;
  const timestamp =
    occurredAt && !Number.isNaN(occurredAt.getTime()) ? occurredAt : null;

  return (
    <div
      className={cn(
        "border-l-2 py-1 pl-3",
        injected ? "border-border bg-muted/20" : "border-primary/60 bg-muted/40",
      )}
      data-testid="conversation-prompt-card"
    >
      <div className="mb-1 flex items-center gap-2 text-[10px] text-muted-foreground">
        {injected ? (
          <Badge variant="outline" className="text-[10px]">
            injected by the harness
          </Badge>
        ) : null}
        {timestamp ? (
          <span title={timestamp.toLocaleString()}>{formatRelative(timestamp)}</span>
        ) : null}
        <span className="font-mono">#{prompt.seq}</span>
      </div>
      <p
        id={bodyId}
        className={cn(
          "max-w-[72ch] whitespace-pre-wrap text-sm leading-6",
          injected ? "text-muted-foreground" : "text-foreground",
          injected && !expanded && "line-clamp-3",
        )}
      >
        {highlight(prompt.text, query)}
      </p>
      {injected ? (
        <button
          type="button"
          className="mt-1 text-[10px] text-muted-foreground underline-offset-2 hover:underline"
          aria-expanded={expanded}
          aria-controls={bodyId}
          onClick={() => setExpanded((value) => !value)}
          onKeyDown={(event) => {
            // Explicit, with `preventDefault`, so the browser does not also
            // synthesise a click and toggle twice.
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              setExpanded((value) => !value);
            }
          }}
        >
          {expanded ? "Show less" : "Show full"}
        </button>
      ) : null}
    </div>
  );
}

/** Mark the in-page filter's match, without touching the rest of the text. */
function highlight(text: string, query: string | undefined): ReactNode {
  const needle = query?.trim() ?? "";
  if (!needle) return text;
  const index = text.toLowerCase().indexOf(needle.toLowerCase());
  if (index < 0) return text;
  return (
    <>
      {text.slice(0, index)}
      <mark className="rounded-sm bg-primary/20 text-foreground">
        {text.slice(index, index + needle.length)}
      </mark>
      {text.slice(index + needle.length)}
    </>
  );
}
