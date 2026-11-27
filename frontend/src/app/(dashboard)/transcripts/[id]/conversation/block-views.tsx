"use client";

/**
 * The two block views that carry model output: prose and thinking.
 *
 * Assistant prose goes through the same Streamdown pipeline the chat uses, so
 * a code fence in a transcript is highlighted exactly as it is in a chat
 * message. Thinking is collapsed — it is context for a reader who is already
 * suspicious of a step, not something to scroll past on the way to the work.
 */

import { memo, useId } from "react";
import { ChevronRight } from "lucide-react";
import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";

import { cn } from "@/lib/utils";
import {
  matchFetchedTelemetryEvent,
  useTelemetryEventPayload,
  type EventListResponse,
} from "@/lib/api/telemetry";

import { useDisclosure, useLatch } from "./disclosure";
import { EventTime } from "./event-time";
import { DISCLOSURE_FOCUS } from "./markers";
import type { ConversationTextBlock, ConversationThinkingBlock } from "./model";
import { extractBlocks, inferTool } from "./payload";

/**
 * Matches MessageBubble's assistant markdown so chat and transcript agree,
 * plus heading rules.
 *
 * THE HEADING RULES ARE WRITTEN AS DESCENDANT SELECTORS ON PURPOSE. The
 * obvious spelling — `prose-h2:text-15` — compiles to a `:where()`
 * target, which Tailwind gives ZERO specificity so that a typography plugin
 * never fights an author's own class. Streamdown does not emit bare headings:
 * it renders `<h2 class="mt-6 mb-2 font-semibold text-2xl">`, and an element
 * class (0,1,0) beats a `:where()` rule (0,0,0) every time. The result was a
 * transcript whose `## What the handler does today` rendered at 24px — the
 * largest text on a page whose own identity line is 14px, in a surface that
 * is quoting the model rather than being written by it.
 *
 * `[&_h2]:…` compiles to `.<class> h2`, specificity (0,1,1), which outranks
 * the element class without `!important` anywhere. A transcript has no
 * headline: h1 16px, h2 15px, h3 14px, all under the page title.
 */
export const MARKDOWN_CLASS =
  "max-w-none [&_code]:text-xs [&_pre]:rounded [&_pre]:bg-muted [&_pre]:p-3 [&_table]:my-2 [&_th]:border [&_th]:px-2 [&_th]:py-1 [&_td]:border [&_td]:px-2 [&_td]:py-1 [&_h1]:text-base [&_h2]:text-15 [&_h3]:text-sm [&_h4]:text-sm [&_:is(h1,h2,h3,h4)]:font-semibold [&_:is(h1,h2,h3,h4)]:mt-5 [&_:is(h1,h2,h3,h4)]:mb-2";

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
      // `conversation-markdown` is a HOOK, not a style: Streamdown renders
      // its own copy control inside a code fence and gives it no focus ring,
      // and its className is not ours to add one to. The scoped rule in
      // `globals.css` reaches it through this class.
      className={cn("conversation-markdown", MARKDOWN_CLASS, className)}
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
      className="group relative max-w-[72ch] border-l-2 border-foreground/40 pl-3 text-sm leading-tight text-foreground md:leading-6"
      data-testid="conversation-text-block"
    >
      {/*
        The sequence number is how a reader cites a line back — but it is
        reference material, not content, so it only surfaces on hover or when
        something inside the row takes focus.

        Hidden VISUALLY, not structurally: `display:none` removes the seq from
        the accessibility tree, and a plain prose row usually contains nothing
        focusable, so `group-focus-within` can never fire — which left the one
        handle for citing a row available to a mouse and to nothing else.

        The TIME sits beside it for the same reason it does on a tool card:
        the two rows share a meta line, and a reader comparing a passage of
        prose against the call below it should not have to switch surfaces to
        find out when it was said. It was never missing from the model, only
        from the props.
      */}
      <span
        data-testid="conversation-row-meta"
        className="absolute right-0 -top-4 font-mono text-3xs text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100"
      >
        #{block.seq}
        {block.occurredAt ? (
          <>
            {" · "}
            <EventTime iso={block.occurredAt} />
          </>
        ) : null}
      </span>
      {block.truncated ? (
        <HydratedProse block={block} kind="text" />
      ) : (
        <ConversationMarkdown text={block.text} />
      )}
    </div>
  );
});

/**
 * A clipped block, plus the tail the summary payload does not carry.
 *
 * Summary mode is the ONLY mode this view requests and it caps a block at 500
 * characters, so a long answer simply ended — nothing on screen said more
 * existed, and a cross-session search hit past the cut pointed at text that
 * could never be shown. The backend now SAYS when it clipped (`truncated`);
 * this goes and gets the rest on demand, the same way `MissingDiffNotice`
 * already fetches an edit's full hunk.
 *
 * Its own component so the 99% of rows that were never clipped keep their
 * hook count — a transcript is thousands of rows, and a fetch hook on each
 * one that can never fire is pure overhead.
 */
function HydratedProse({
  block,
  kind,
}: {
  block: ConversationTextBlock | ConversationThinkingBlock;
  kind: "text" | "thinking";
}) {
  const [requested, request] = useLatch(`${block.id}:full-text`);
  const { data, error, isLoading, mutate } = useTelemetryEventPayload(
    block.event.session_id,
    block.seq,
    requested,
  );
  const full = fullBlockText(data, block, kind);

  return (
    <>
      <ConversationMarkdown text={full ?? block.text ?? ""} />
      {full === null ? (
        <p
          className="mt-1 text-3xs text-muted-foreground"
          data-testid="conversation-text-truncated"
        >
          {error
            ? `The full ${kind} could not be loaded: ${error.message}`
            : isLoading
              ? "Loading the full payload…"
              : requested
                ? "The full payload carries no more of this block."
                : "Truncated by the summary payload."}{" "}
          {!requested || error ? (
            <button
              type="button"
              className={cn("underline-offset-2 hover:underline", DISCLOSURE_FOCUS)}
              onClick={() => {
                // Re-setting a latch that is already set leaves the SWR key
                // unchanged, so a retry has to go through `mutate`.
                if (requested) void mutate();
                else request();
              }}
            >
              {error ? "Try again" : "Show the full text"}
            </button>
          ) : null}
        </p>
      ) : null}
    </>
  );
}

/**
 * The full text for a clipped block, or null while it has not arrived.
 *
 * Reads the block back out of the full payload by INDEX within the event: the
 * ids are `blk-<event.id>-<index>` over the summary projection, and the full
 * projection walks the same content array in the same order.
 */
function fullBlockText(
  data: EventListResponse | undefined,
  block: ConversationTextBlock | ConversationThinkingBlock,
  kind: "text" | "thinking",
): string | null {
  const fetched = matchFetchedTelemetryEvent(data, block.event);
  if (!fetched) return null;
  const index = Number(block.id.slice(block.id.lastIndexOf("-") + 1));
  if (!Number.isFinite(index)) return null;
  const candidate = extractBlocks(fetched, inferTool(fetched))[index];
  if (!candidate || candidate.kind !== kind) return null;
  const text = candidate.text;
  // Only when it genuinely carries MORE: a full payload that happens to be
  // the same length has nothing to reveal, and swapping it in would make the
  // notice vanish while the reader looks at identical text.
  return text && text.length > (block.text?.length ?? 0) ? text : null;
}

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
  const [open, toggleOpen] = useDisclosure(block.id);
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
        className={cn(
          "flex items-center gap-1.5 text-xs italic text-muted-foreground hover:text-foreground",
          DISCLOSURE_FOCUS,
        )}
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={toggleOpen}
        onKeyDown={(event) => {
          // Explicit, with `preventDefault`, so the browser does not also
          // synthesise a click and toggle twice.
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            toggleOpen();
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
            {block.truncated ? (
              <HydratedProse block={block} kind="thinking" />
            ) : (
              <ConversationMarkdown text={block.text} />
            )}
          </div>
        ) : null}
      </div>
    </div>
  );
}
