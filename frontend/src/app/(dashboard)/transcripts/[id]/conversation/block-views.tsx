"use client";

/**
 * The two block views that carry model output: prose and thinking.
 *
 * Assistant prose goes through the same Streamdown pipeline the chat uses, so
 * a code fence in a transcript is highlighted exactly as it is in a chat
 * message. Thinking is collapsed — it is context for a reader who is already
 * suspicious of a step, not something to scroll past on the way to the work.
 */

import { memo, useId, useState } from "react";
import { ChevronRight } from "lucide-react";
import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";

import { cn } from "@/lib/utils";

import type { ConversationTextBlock, ConversationThinkingBlock } from "./model";

/** Matches MessageBubble's assistant markdown so chat and transcript agree. */
const MARKDOWN_CLASS =
  "prose prose-sm max-w-none dark:prose-invert [&_code]:text-xs [&_pre]:rounded [&_pre]:bg-muted [&_pre]:p-3 [&_table]:my-2 [&_th]:border [&_th]:px-2 [&_th]:py-1 [&_td]:border [&_td]:px-2 [&_td]:py-1";

export function ConversationMarkdown({ text, className }: { text: string; className?: string }) {
  return (
    <Streamdown className={cn(MARKDOWN_CLASS, className)} plugins={{ code }} isAnimating={false}>
      {text}
    </Streamdown>
  );
}

/** Assistant prose, held to a readable measure. */
export const TextBlockView = memo(function TextBlockView({
  block,
}: {
  block: ConversationTextBlock;
}) {
  return (
    <div
      className="max-w-[72ch] text-sm leading-6 text-foreground"
      data-testid="conversation-text-block"
    >
      <ConversationMarkdown text={block.text} />
    </div>
  );
});

function thinkingLabel(block: ConversationThinkingBlock): string {
  if (block.redacted) return "Thinking (redacted)";
  // Most providers ship no duration on a thinking block at all — `null` is the
  // normal case, not a degraded one, so the bare word has to read well.
  if (block.durationMs === null) return "Thinking";
  const seconds = Math.max(1, Math.round(block.durationMs / 1000));
  return `Thought for ${seconds}s`;
}

/**
 * Extended thinking, collapsed to one muted line. Redacted thinking has
 * nothing behind the disclosure, so it does not get one.
 */
export function ThinkingBlockView({ block }: { block: ConversationThinkingBlock }) {
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  const label = thinkingLabel(block);

  // Redacted thinking has no text by construction; a `thinking` block whose
  // text the provider simply omitted has none either, and neither has a body
  // worth a disclosure that opens onto nothing.
  if (block.redacted || !block.text) {
    return (
      <p
        className="text-xs italic text-muted-foreground"
        data-testid="conversation-thinking-block"
      >
        {label}
      </p>
    );
  }

  return (
    <div data-testid="conversation-thinking-block">
      <button
        type="button"
        className="flex items-center gap-1.5 text-xs italic text-muted-foreground hover:text-foreground"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen((value) => !value)}
        onKeyDown={(event) => {
          // Explicit, with `preventDefault`, so the browser does not also
          // synthesise a click and toggle twice.
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            setOpen((value) => !value);
          }
        }}
      >
        <ChevronRight
          aria-hidden
          className={cn("size-3.5 shrink-0 transition-transform", open && "rotate-90")}
        />
        <span>{label}</span>
      </button>
      <div id={bodyId} hidden={!open}>
        {open ? (
          <div className="mt-1 max-w-[72ch] border-l pl-3 text-xs leading-5 text-muted-foreground">
            <ConversationMarkdown text={block.text} />
          </div>
        ) : null}
      </div>
    </div>
  );
}
