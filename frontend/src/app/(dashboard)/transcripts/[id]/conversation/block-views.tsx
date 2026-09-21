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

/**
 * Matches MessageBubble's assistant markdown so chat and transcript agree,
 * plus heading rules. `prose-sm` renders an `h2` at ~20px — larger than the
 * 14px page title — so a model that wrote `## Findings` outranked the page it
 * is quoted on. The headings are pulled back under the page's own scale.
 */
export const MARKDOWN_CLASS =
  "prose prose-sm max-w-none dark:prose-invert [&_code]:text-xs [&_pre]:rounded [&_pre]:bg-muted [&_pre]:p-3 [&_table]:my-2 [&_th]:border [&_th]:px-2 [&_th]:py-1 [&_td]:border [&_td]:px-2 [&_td]:py-1 prose-headings:font-semibold prose-h1:text-base prose-h2:text-[15px] prose-h3:text-sm prose-headings:mt-5 prose-headings:mb-2";

/**
 * A download button on every fence is noise in a transcript — the reader is
 * auditing a session, not collecting files — so copy stays and download goes.
 * The code plugin itself has no such option (`CodePluginOptions` only takes
 * `themes`); the controls live on Streamdown.
 */
const MARKDOWN_CONTROLS = {
  code: { copy: true, download: false },
  table: { copy: true, download: false, fullscreen: false },
  mermaid: false,
} as const;

export function ConversationMarkdown({ text, className }: { text: string; className?: string }) {
  return (
    <Streamdown
      className={cn(MARKDOWN_CLASS, className)}
      plugins={{ code }}
      controls={MARKDOWN_CONTROLS}
      isAnimating={false}
    >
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
      className="group relative max-w-[72ch] text-sm leading-6 text-foreground"
      data-testid="conversation-text-block"
    >
      {/*
        The sequence number is how a reader cites a line back — but it is
        reference material, not content, so it only surfaces on hover or when
        something inside the row takes focus. A text block carries no
        timestamp of its own, so there is nothing else to show here.

        Hidden VISUALLY, not structurally: `display:none` removes the seq from
        the accessibility tree, and a plain prose row usually contains nothing
        focusable, so `group-focus-within` can never fire — which left the one
        handle for citing a row available to a mouse and to nothing else.
      */}
      <span
        data-testid="conversation-row-meta"
        className="absolute right-0 -top-4 font-mono text-[10px] text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100"
      >
        #{block.seq}
      </span>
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
