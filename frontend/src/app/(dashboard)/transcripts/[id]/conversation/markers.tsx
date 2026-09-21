"use client";

/**
 * The thin structural lines between the work: a compaction, a blocked hook,
 * an interruption, a rewind.
 *
 * None of these are things the agent said, so none of them get a card. They
 * are single quiet rules the eye can skip, which is also what keeps them
 * honest — a reader who never notices the compaction line has lost nothing,
 * and a reader wondering why context vanished finds it exactly where it
 * happened.
 */

import { memo, useId } from "react";
import { ChevronDown, GitBranch } from "lucide-react";

import { cn } from "@/lib/utils";

import type {
  ConversationMarkerBlock,
  ConversationMarkerVariant,
  ConversationRewindBlock,
} from "./model";

/** Said the same way here as in the Events view, deliberately. */
const FORK_EXPLANATION =
  "These events were undone by a rewind and are not part of the final conversation.";

/**
 * Fallback only. The builder localises every marker into `block.label`
 * (`MARKER_LABELS` in model.ts) — including the ones it words per event, like
 * an unmatched tool result — so this is what a hand-built block or a future
 * variant with no label falls back to, never the normal path.
 */
const DEFAULT_LABEL: Record<ConversationMarkerVariant, string> = {
  compaction: "context compacted",
  hook_blocked: "a hook blocked this step",
  hook: "a hook ran",
  interruption: "interrupted by the user",
  plan: "plan updated",
  denial: "tool call denied",
  permission: "permission mode changed",
  system: "system message",
  other: "event",
};

function oneLine(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

/**
 * A marker block. Full width, hairline, muted — never a card.
 */
export const InlineMarker = memo(function InlineMarker({
  block,
}: {
  block: ConversationMarkerBlock;
}) {
  const label = block.label || DEFAULT_LABEL[block.variant] || DEFAULT_LABEL.other;

  if (block.variant === "compaction") {
    return (
      <div className="flex items-center gap-2" data-testid="conversation-marker">
        <span className="h-px flex-1 bg-border" />
        <span className="text-[10px] uppercase tracking-wide text-muted-foreground">
          {label}
        </span>
        <span className="h-px flex-1 bg-border" />
      </div>
    );
  }

  if (block.variant === "hook_blocked") {
    const detail = block.detail ? oneLine(block.detail) : null;
    return (
      <p
        className="truncate rounded-md border border-surface-warning-border bg-surface-warning px-2 py-1 text-[11px] text-surface-warning-foreground"
        data-testid="conversation-marker"
        title={block.detail ?? undefined}
      >
        {detail ? `${label} · ${detail}` : label}
      </p>
    );
  }

  return (
    <p className="text-[11px] text-muted-foreground" data-testid="conversation-marker">
      {label}
    </p>
  );
});

/**
 * A rewound run, collapsed. Dashed and explicitly labelled so nobody reads
 * abandoned work as work that happened — same treatment, same words and same
 * icon as the Events view's fork group.
 */
export function RewindGroup({
  block,
  expanded,
  onToggle,
  children,
}: {
  block: ConversationRewindBlock;
  expanded: boolean;
  onToggle: () => void;
  children?: React.ReactNode;
}) {
  const bodyId = useId();
  // The builder hands back the abandoned EVENTS, not folded blocks: what was
  // undone was never rendered, so counting steps is the honest summary.
  const steps = block.events.length;
  const label =
    `undone by a rewind · ${steps} step${steps === 1 ? "" : "s"}` +
    ` · #${block.startSeq}–#${block.endSeq}`;

  return (
    <div
      className="rounded-md border border-dashed border-muted-foreground/40 bg-muted/10"
      data-testid="conversation-rewind-group"
      title={FORK_EXPLANATION}
    >
      <button
        type="button"
        className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-xs text-muted-foreground hover:text-foreground"
        aria-expanded={expanded}
        aria-controls={bodyId}
        aria-label={`${label}. ${FORK_EXPLANATION}`}
        onClick={onToggle}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            onToggle();
          }
        }}
      >
        <ChevronDown
          aria-hidden
          className={cn("size-3.5 shrink-0 transition-transform", !expanded && "-rotate-90")}
        />
        <GitBranch aria-hidden className="size-3.5 shrink-0" />
        <span className="min-w-0 truncate">{label}</span>
      </button>
      <div id={bodyId} hidden={!expanded}>
        {expanded ? (
          <div className="space-y-2 border-t border-dashed border-muted-foreground/40 p-2">
            <p className="text-[10px] text-muted-foreground">{FORK_EXPLANATION}</p>
            {children}
          </div>
        ) : null}
      </div>
    </div>
  );
}
