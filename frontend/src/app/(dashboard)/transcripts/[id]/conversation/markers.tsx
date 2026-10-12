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

import { memo, useId, useState } from "react";
import { Bell, ChevronRight, GitBranch, Settings2, Wrench } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

import type {
  ConversationMarkerBlock,
  ConversationMarkerEntry,
  ConversationMarkerVariant,
  ConversationRewindBlock,
} from "./model";

/**
 * The one focus ring every disclosure in the conversation wears.
 *
 * Shared rather than repeated: six of the twenty-three disclosures — the
 * three `Thinking` buttons, two `Show less` and the rewind group — had no
 * `focus-visible` rule at all, so a keyboard reader tabbing the transcript
 * lost the caret at exactly the rows that open onto something.
 */
export const DISCLOSURE_FOCUS =
  "rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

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
  orphan_result: "result without a call",
  task_notification: "task notification",
  other: "event",
};

function oneLine(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

/**
 * A marker block. Full width, hairline, muted — never a card.
 *
 * `count` is the size of the run of identical markers this one stands for
 * (`flattenConversation` merges them into one row). It also arrives on the
 * block itself as `mergedCount`, so a caller that just forwards `row.block`
 * still renders the group honestly; an explicit prop wins.
 *
 * The disclosure is CONTROLLED whenever `expanded` is supplied, and the
 * conversation view always supplies it. Marker rows live in a virtualized
 * list that unmounts everything outside the window, so state kept here is
 * state the reader loses by scrolling past their own open payload and back —
 * the same reason `expandedRewinds` was lifted for `RewindGroup`. The
 * uncontrolled fallback is for a standalone render (a test, a future surface
 * with no list around it), never for the reading view.
 */
export const InlineMarker = memo(function InlineMarker({
  block,
  count,
  expanded,
  onToggle,
}: {
  block: ConversationMarkerBlock;
  count?: number;
  /** Omit for the uncontrolled fallback; the conversation view always passes it. */
  expanded?: boolean;
  onToggle?: () => void;
}) {
  const bodyId = useId();
  const [localOpen, setLocalOpen] = useState(false);
  const controlled = expanded !== undefined;
  const open = controlled ? expanded : localOpen;
  const setOpen = () => {
    if (controlled) onToggle?.();
    else setLocalOpen((value) => !value);
  };
  const base = block.label || DEFAULT_LABEL[block.variant] || DEFAULT_LABEL.other;
  const merged = count ?? block.mergedCount ?? 1;
  const label = merged > 1 ? `${base} (${merged})` : base;

  if (block.variant === "compaction") {
    /*
     * The summary that replaced the transcript belongs BEHIND the rule that
     * announces it: rendered as assistant prose it read as something the
     * agent said, in the middle of the boundary. A compaction with no
     * summary keeps the plain rule — nothing to open, so no affordance.
     */
    return (
      <div data-testid="conversation-marker" data-variant={block.variant}>
        <div className="flex items-center gap-2">
          <span className="h-px flex-1 bg-border" />
          {block.detail ? (
            <button
              type="button"
              className={cn(
                "flex items-center gap-1 text-[10px] uppercase tracking-wide text-muted-foreground hover:text-foreground",
                DISCLOSURE_FOCUS,
              )}
              aria-expanded={open}
              aria-controls={bodyId}
              onClick={setOpen}
            >
              <ChevronRight
                aria-hidden
                className={cn("size-3 shrink-0 transition-transform", open && "rotate-90")}
              />
              <span>{label}</span>
            </button>
          ) : (
            <span className="text-[10px] uppercase tracking-wide text-muted-foreground">
              {label}
            </span>
          )}
          <span className="h-px flex-1 bg-border" />
        </div>
        <div id={bodyId} hidden={!open}>
          {open && block.detail ? (
            <div className="mt-1.5 rounded-md border bg-muted/30 px-3 py-2 text-[11px] leading-5 whitespace-pre-wrap text-muted-foreground">
              {block.detail}
            </div>
          ) : null}
        </div>
      </div>
    );
  }

  if (block.variant === "task_notification") {
    /*
     * The harness reporting that background work finished, written into the
     * transcript as a user line. One quiet row that says so (a bell, the
     * status, the summary the envelope carries) instead of a prompt the reader
     * appears to have typed; the raw envelope, `<result>` included, sits
     * behind the chevron.
     */
    const note = block.notification;
    const summary = note?.summary ? oneLine(note.summary) : null;
    const heading = (
      <>
        <Bell aria-hidden className="size-3.5 shrink-0" />
        <span className="shrink-0">{label}</span>
        {note?.status ? (
          <Badge
            variant="outline"
            className="h-4 shrink-0 px-1 text-[10px] font-normal"
            data-testid="conversation-task-notification-status"
          >
            {note.status}
          </Badge>
        ) : null}
        {summary ? (
          <span className="min-w-0 truncate text-foreground" title={summary}>
            {summary}
          </span>
        ) : null}
      </>
    );
    if (!block.detail) {
      return (
        <p
          className="flex h-6 items-center gap-1.5 text-[11px] text-muted-foreground"
          data-testid="conversation-marker"
          data-variant={block.variant}
        >
          {heading}
        </p>
      );
    }
    return (
      <div data-testid="conversation-marker" data-variant={block.variant}>
        <button
          type="button"
          className={cn(
            "flex h-6 w-full min-w-0 items-center gap-1.5 text-left text-[11px] text-muted-foreground hover:text-foreground",
            DISCLOSURE_FOCUS,
          )}
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={setOpen}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              setOpen();
            }
          }}
        >
          <ChevronRight
            aria-hidden
            className={cn("size-3.5 shrink-0 transition-transform", open && "rotate-90")}
          />
          {heading}
        </button>
        <div id={bodyId} hidden={!open}>
          {open ? (
            <>
              <pre className="mt-1 max-w-[72ch] overflow-x-auto border-l pl-3 text-[11px] leading-5 whitespace-pre-wrap text-muted-foreground">
                {block.detail}
              </pre>
              {note?.truncated ? (
                <p
                  className="mt-1 pl-3 text-[10px] text-muted-foreground"
                  data-testid="conversation-task-notification-truncated"
                >
                  Truncated by the summary payload.
                </p>
              ) : null}
            </>
          ) : null}
        </div>
      </div>
    );
  }

  if (block.variant === "hook_blocked") {
    /*
     * The bar IS the summary row of a disclosure, rather than a paragraph.
     * At ≥800px the whole message fits on it, which is why it looked
     * finished — but this was the one marker with no `aria-expanded` and no
     * way to reach the raw hook payload (which hook, on which file), and at
     * a narrower width the message is simply truncated with nowhere to go.
     */
    const detail = block.detail ? oneLine(block.detail) : null;
    const summary = detail ? `${label} · ${detail}` : label;
    if (!block.detail) {
      return (
        <p
          className="truncate rounded-md border border-surface-warning-border bg-surface-warning px-2 py-1 text-[11px] text-surface-warning-foreground"
          data-testid="conversation-marker"
          data-variant={block.variant}
        >
          {summary}
        </p>
      );
    }
    return (
      <div data-testid="conversation-marker" data-variant={block.variant}>
        <button
          type="button"
          className={cn(
            "flex w-full items-center gap-1.5 rounded-md border border-surface-warning-border bg-surface-warning px-2 py-1 text-left text-[11px] text-surface-warning-foreground",
            DISCLOSURE_FOCUS,
          )}
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={setOpen}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              setOpen();
            }
          }}
        >
          <ChevronRight
            aria-hidden
            className={cn("size-3.5 shrink-0 transition-transform", open && "rotate-90")}
          />
          <span className="min-w-0 flex-1 truncate">{summary}</span>
        </button>
        <div id={bodyId} hidden={!open}>
          {open ? <MarkerBody block={block} /> : null}
        </div>
      </div>
    );
  }

  // Nothing behind the chevron means no chevron — the same rule
  // `ThinkingBlockView` follows for thinking a provider left out. A
  // disclosure that opens onto nothing is worse than a quiet line.
  if (!block.detail) {
    return (
      <p
        className="text-[11px] text-muted-foreground"
        data-testid="conversation-marker"
        data-variant={block.variant}
      >
        {label}
      </p>
    );
  }

  /*
   * Everything else — system, hooks, plans, permissions, denials, an
   * interruption, an orphaned tool result — is a 24px disclosure over the
   * payload the builder already put in `detail` and nobody could see.
   *
   * An orphan result deliberately renders here rather than as a `ToolCard`
   * with an `orphan` flag: there is no call to card it against, and the card
   * lives in a file this change does not own. The disclosure still gets the
   * reader to the output, which is the whole point.
   */
  const Icon = block.variant === "orphan_result" ? Wrench : Settings2;

  return (
    <div data-testid="conversation-marker" data-variant={block.variant}>
      <button
        type="button"
        className={cn(
          "flex h-6 items-center gap-1.5 text-[11px] text-muted-foreground hover:text-foreground",
          DISCLOSURE_FOCUS,
        )}
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={setOpen}
        onKeyDown={(event) => {
          // Explicit, with `preventDefault`, so the browser does not also
          // synthesise a click and toggle twice.
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            setOpen();
          }
        }}
      >
        <ChevronRight
          aria-hidden
          className={cn("size-3.5 shrink-0 transition-transform", open && "rotate-90")}
        />
        <Icon aria-hidden className="size-3.5 shrink-0" />
        <span className="min-w-0 truncate">{label}</span>
      </button>
      <div id={bodyId} hidden={!open}>
        {open ? <MarkerBody block={block} /> : null}
      </div>
    </div>
  );
});

/**
 * What is behind a marker's chevron.
 *
 * Two shapes, chosen by whether the payload has a NAME. A run of plumbing
 * events does — `session_meta`, `token_usage` — and each one's summary line
 * belongs beside the type it came from, with the seq that cites it; that is
 * the row `System (2)` should always have expanded to, instead of the two
 * bare words it showed. Everything else (an orphaned tool result, a hook's
 * stderr) is one block of output with nothing to label, so it keeps the
 * `<pre>`.
 */
function MarkerBody({ block }: { block: ConversationMarkerBlock }) {
  const entries: ConversationMarkerEntry[] = block.entries ?? [
    { id: block.id, seq: block.seq, label: block.detailLabel, detail: block.detail },
  ];
  const labelled = entries.filter((entry) => entry.label !== null);

  if (labelled.length === 0) {
    if (!block.detail) return null;
    return (
      <pre className="mt-1 max-w-[72ch] overflow-x-auto border-l pl-3 text-[11px] leading-5 whitespace-pre-wrap text-muted-foreground">
        {block.detail}
      </pre>
    );
  }

  return (
    <dl
      className="mt-1 grid max-w-[72ch] grid-cols-[max-content_1fr_max-content] items-baseline gap-x-3 gap-y-1 border-l pl-3 text-[11px] leading-5"
      data-testid="conversation-marker-entries"
    >
      {entries.map((entry) => (
        <div key={entry.id} className="contents">
          <dt className="font-mono text-muted-foreground">{entry.label ?? "payload"}</dt>
          <dd className="min-w-0 break-words text-foreground">
            {entry.detail ?? <span className="text-muted-foreground">no payload recorded</span>}
          </dd>
          <span className="font-mono text-[10px] text-muted-foreground/70">#{entry.seq}</span>
        </div>
      ))}
    </dl>
  );
}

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
  // Counted in EVENTS, not in the folded blocks behind the disclosure: the
  // label is a measure of how much was undone, and one event can fold to
  // several blocks or to none.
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
        className={cn(
          "flex w-full items-center gap-2 px-2 py-1.5 text-left text-xs text-muted-foreground hover:text-foreground",
          DISCLOSURE_FOCUS,
        )}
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
        {/* Closed points right, open points down — the one disclosure in this
            view that animated the other way round now matches the rest. */}
        <ChevronRight
          aria-hidden
          className={cn("size-3.5 shrink-0 transition-transform", expanded && "rotate-90")}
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
