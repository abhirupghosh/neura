"use client";

import { useState, type CSSProperties } from "react";
import {
  AlarmClock,
  Calendar,
  Check,
  ExternalLink,
  MoreHorizontal,
  X,
} from "lucide-react";

import type { Todo } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

const STATUS_VARIANT: Record<string, "default" | "secondary" | "outline"> = {
  active: "outline",
  snoozed: "secondary",
  suggested: "outline",
  done: "secondary",
  dismissed: "outline",
};

function isOverdue(todo: Todo): boolean {
  if (!todo.due_at) return false;
  return new Date(todo.due_at).getTime() < Date.now();
}

function formatDue(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

/**
 * One row in the web to-do list. Shows the title, status, due date, and the
 * provenance backlinks (deep links from ``todo_sources.source_ref``). The
 * action row exposes the mutations the list UI drives — complete, snooze (one
 * day), and dismiss — each owner-scoped server-side. Handlers are passed in
 * by the page so this component stays presentational + testable.
 */
export function TodoCard({
  todo,
  onComplete,
  onSnooze,
  onDismiss,
  busy = false,
  enterIndex,
}: {
  todo: Todo;
  onComplete: (todo: Todo) => void;
  onSnooze: (todo: Todo) => void;
  onDismiss: (todo: Todo) => void;
  busy?: boolean;
  /**
   * Position in a list, used to stagger the mount entrance (rule 5). When
   * omitted the card enters immediately — correct for standalone use.
   */
  enterIndex?: number;
}) {
  const [showActions, setShowActions] = useState(false);
  const overdue = isOverdue(todo);
  const singleLine =
    !todo.notes &&
    !todo.due_at &&
    !(todo.status === "snoozed" && todo.defer_until) &&
    todo.sources.length === 0;
  // Cap the stagger so a long list doesn't visibly crawl; ~70ms reads as a
  // deliberate cascade rather than a slideshow.
  const enterDelay =
    enterIndex != null ? `${Math.min(enterIndex, 8) * 70}ms` : undefined;

  return (
    <article
      data-testid="todo-card"
      data-status={todo.status}
      className={cn(
        // Rule 5/4: a finite entrance keyframe (feel-fade-in-up) on mount only;
        // hover/press depth is a named CSS transition (feel-lift), never a
        // keyframe — so it interrupts cleanly mid-flight.
        // Rule 3: feel-lift layers a brighter shadow on hover for depth on top
        // of the resting border rather than thickening the border.
        "group feel-lift feel-fade-in-up rounded-xl border bg-card p-4 shadow-sm",
        enterDelay && "delay-var",
        overdue && "ring-1 ring-destructive/30"
      )}
      style={
        enterDelay
          ? ({ "--delay": enterDelay } as CSSProperties)
          : undefined
      }
    >
      <div className={cn("flex gap-3", singleLine ? "items-center" : "items-start")}>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-pretty text-body font-normal text-foreground">
              {todo.title}
            </h3>
            <Badge
              variant={STATUS_VARIANT[todo.status] ?? "outline"}
              className="shrink-0"
            >
              <span className="capitalize">{todo.status}</span>
            </Badge>
          </div>

          {todo.notes && (
            // Rule 10: text-pretty (feel-pretty) avoids a single-word orphan on
            // the last line of free-text notes.
            <p className="feel-pretty mt-1 text-sm leading-relaxed text-muted-foreground">
              {todo.notes}
            </p>
          )}

          {(todo.due_at || (todo.status === "snoozed" && todo.defer_until)) && (
            <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
              {todo.due_at && (
                <span
                  className={cn(
                    // Rule 9: tabular-nums so the date digits don't reflow the row
                    // as they change across todos.
                    "feel-tabular flex items-center gap-1",
                    overdue && "text-surface-error-foreground"
                  )}
                >
                  <Calendar className="size-3" aria-hidden />
                  {overdue ? "overdue — due " : "due "}
                  {formatDue(todo.due_at)}
                  {todo.due_is_inferred && (
                    <span className="text-muted-foreground">(inferred)</span>
                  )}
                </span>
              )}
              {todo.status === "snoozed" && todo.defer_until && (
                <span className="feel-tabular flex items-center gap-1">
                  <AlarmClock className="size-3" aria-hidden />
                  snoozed until {formatDue(todo.defer_until)}
                </span>
              )}
            </div>
          )}

          {todo.sources.length > 0 && (
            <div
              data-testid="todo-card-sources"
              className="mt-2 flex flex-wrap gap-1.5"
            >
              {todo.sources.map((source) =>
                source.source_ref ? (
                  <a
                    key={source.id}
                    data-testid="todo-source-link"
                    href={source.source_ref}
                    target="_blank"
                    rel="noopener noreferrer"
                    title={source.raw_excerpt ?? undefined}
                    aria-label={`${source.source_type} source, opens in a new tab`}
                    className="inline-flex min-h-6 items-center gap-1 rounded-full border border-border bg-muted/40 px-2 text-caption font-medium text-muted-foreground transition-prop-ink duration-150-120 ease-out-press hover:text-foreground focus-visible:ring-1 focus-visible:ring-button-border-focus focus-visible:outline-none active:scale-[0.96]"
                  >
                    <ExternalLink className="size-3" aria-hidden />
                    {source.source_type}
                  </a>
                ) : (
                  <span
                    key={source.id}
                    data-testid="todo-source-badge"
                    title={source.raw_excerpt ?? undefined}
                    className="inline-flex min-h-6 items-center gap-1 rounded-full border border-border bg-muted/40 px-2 text-caption font-medium text-muted-foreground"
                  >
                    {source.source_type}
                  </span>
                )
              )}
            </div>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          <Button
            type="button"
            variant="ghost"
            size="icon"
            // Rule 16: visual box stays 36px; feel-hit extends the touch target
            // to 40x40 via a transparent pseudo-element. gap-1.5 keeps the two
            // expanded targets from colliding.
            className="feel-hit"
            disabled={busy}
            aria-label={`Complete ${todo.title}`}
            title="Mark done"
            onClick={() => onComplete(todo)}
          >
            <Check className="size-4" />
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="feel-hit"
            aria-label={`More actions for ${todo.title}`}
            aria-expanded={showActions}
            onClick={() => setShowActions((v) => !v)}
          >
            <MoreHorizontal className="size-4" />
          </Button>
        </div>
      </div>

      {showActions && (
        // Rule 5/6: the secondary-action row enters as one semantic chunk with
        // a small fixed translateY (feel-fade-in-up = 4px), never a full-height
        // collapse animation.
        <div className="feel-fade-in-up mt-3 flex flex-wrap gap-2 border-t pt-3">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy}
            onClick={() => onSnooze(todo)}
          >
            <AlarmClock className="mr-1 size-3.5" />
            Snooze 1 day
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy}
            onClick={() => onDismiss(todo)}
          >
            <X className="mr-1 size-3.5" />
            Dismiss
          </Button>
        </div>
      )}
    </article>
  );
}
