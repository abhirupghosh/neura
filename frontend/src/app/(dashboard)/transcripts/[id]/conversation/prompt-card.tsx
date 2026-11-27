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

import { useId, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

import { useDisclosure } from "./disclosure";
import { EventTime } from "./event-time";
import { DISCLOSURE_FOCUS } from "./markers";
import type { ConversationTurn } from "./model";

/**
 * Who typed it.
 *
 * `human` and `unknown` (Codex and Grok send no userType) are the reader.
 * `parent_agent` is the brief that opened a subagent. Anything else that
 * still reaches a prompt card is named, never folded into "You".
 */
const SPEAKER_CAPTION: Record<string, string> = {
  human: "You",
  unknown: "You",
  teammate: "Teammate",
  parent_agent: "Agent brief",
  tool_result: "Tool output",
  task_notification: "Task",
};

export function PromptCard({ turn, query }: { turn: ConversationTurn; query?: string }) {
  const [expanded, toggleExpanded] = useDisclosure(`prompt-${turn.id}`);
  const bodyId = useId();
  const prompt = turn.prompt;
  if (!prompt) return null;

  const injected = prompt.injected;
  const brief = prompt.speaker === "parent_agent";
  const caption = SPEAKER_CAPTION[prompt.speaker ?? ""] ?? "You";
  // A long human prompt fills a phone before the reply starts. Clamp it
  // there and keep the full text one tap away. 960 keeps a typical brief,
  // including its closing instruction, on the first screen. Desktop stays
  // unclamped.
  const longHuman = !injected && prompt.text.length > 280;
  const phonePreview = longHuman ? clipAtWord(prompt.text, 960) : prompt.text;
  const phoneClamped = phonePreview !== prompt.text;

  return (
    <div
      className={cn(
        "w-full max-w-[72ch] border-l-2 py-1 pl-3",
        // An injected prompt keeps the indent but not the accent: nobody
        // typed it, so it should not read as loud as a human turn. A brief
        // is the spawning agent, so it does not take the reader's accent.
        injected
          ? "border-transparent bg-muted/20"
          : brief
            ? "border-border bg-muted/25"
            : "border-primary-strong bg-accent",
      )}
      data-testid="conversation-prompt-card"
    >
      <div className="flex items-center gap-2 text-sm text-foreground max-md:mb-0 md:mb-1">
        {injected ? (
          // `bg-muted/40` so the outline is visible against a dark surface.
          <Badge variant="outline-muted">
            <span className="text-3xs">injected by the harness</span>
          </Badge>
        ) : (
          <span data-testid="conversation-prompt-speaker">{caption}</span>
        )}
        <EventTime iso={prompt.occurredAt} />
        <span className="font-mono">#{prompt.seq}</span>
      </div>
      <p
        id={bodyId}
        className={cn(
          "max-w-[72ch] whitespace-pre-wrap text-sm leading-tight md:leading-6",
          injected ? "text-muted-foreground" : "text-foreground",
          injected && !expanded && "line-clamp-3",
        )}
      >
        {phoneClamped && !expanded ? (
          <>
            <span className="md:hidden">{highlight(phonePreview, query)}</span>
            <span className="hidden md:inline">{highlight(prompt.text, query)}</span>
          </>
        ) : (
          highlight(prompt.text, query)
        )}
      </p>
      {injected || phoneClamped ? (
        <button
          type="button"
          className={cn(
            "mt-1 inline-flex items-center text-sm font-medium text-foreground underline underline-offset-2",
            phoneClamped && "min-h-11 md:hidden",
            DISCLOSURE_FOCUS,
          )}
          aria-expanded={expanded}
          aria-controls={bodyId}
          onClick={toggleExpanded}
          onKeyDown={(event) => {
            // Explicit, with `preventDefault`, so the browser does not also
            // synthesise a click and toggle twice.
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              toggleExpanded();
            }
          }}
        >
          {expanded ? "Show less" : "Show full"}
        </button>
      ) : null}
    </div>
  );
}

/** Cut on a space or a newline so a phone preview never stops mid-word. */
function clipAtWord(text: string, maxChars: number): string {
  if (text.length <= maxChars) return text;
  const slice = text.slice(0, maxChars);
  const space = slice.lastIndexOf(" ");
  const line = slice.lastIndexOf("\n");
  const breakAt = Math.max(space, line);
  const cut = breakAt > maxChars * 0.6 ? slice.slice(0, breakAt) : slice;
  return `${cut.replace(/\s+$/, "")}…`;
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
