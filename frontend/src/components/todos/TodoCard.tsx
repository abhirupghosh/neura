"use client";

import { useState } from "react";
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
  active: "default",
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
}: {
  todo: Todo;
  onComplete: (todo: Todo) => void;
  onSnooze: (todo: Todo) => void;
  onDismiss: (todo: Todo) => void;
  busy?: boolean;
}) {
  const [showActions, setShowActions] = useState(false);
  const overdue = isOverdue(todo);

  return (
    <article
      data-testid="todo-card"
      data-status={todo.status}
      className={cn(
        "group rounded-lg border bg-card p-4 shadow-sm transition-colors",
        overdue && "ring-1 ring-destructive/30"
      )}
    >
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h3 className="truncate text-sm font-semibold text-foreground">
              {todo.title}
            </h3>
            <Badge
              variant={STATUS_VARIANT[todo.status] ?? "outline"}
              className="shrink-0 capitalize"
            >
              {todo.status}
            </Badge>
          </div>

          {todo.notes && (
            <p className="mt-1 text-sm leading-relaxed text-muted-foreground">
              {todo.notes}
            </p>
          )}

          <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
            {todo.due_at && (
              <span
                className={cn(
                  "flex items-center gap-1",
                  overdue && "text-rose-600 dark:text-rose-400"
                )}
              >
                <Calendar className="h-3 w-3" aria-hidden />
                {overdue ? "overdue — due " : "due "}
                {formatDue(todo.due_at)}
                {todo.due_is_inferred && (
                  <span className="text-muted-foreground/70">(inferred)</span>
                )}
              </span>
            )}
            {todo.status === "snoozed" && todo.defer_until && (
              <span className="flex items-center gap-1">
                <AlarmClock className="h-3 w-3" aria-hidden />
                snoozed until {formatDue(todo.defer_until)}
              </span>
            )}
          </div>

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
                    className="inline-flex items-center gap-1 rounded-full border border-border bg-muted/40 px-2 py-0.5 text-[11px] font-medium text-muted-foreground transition-colors hover:text-foreground"
                  >
                    <ExternalLink className="h-3 w-3" aria-hidden />
                    {source.source_type}
                  </a>
                ) : (
                  <span
                    key={source.id}
                    data-testid="todo-source-badge"
                    title={source.raw_excerpt ?? undefined}
                    className="inline-flex items-center gap-1 rounded-full border border-border bg-muted/40 px-2 py-0.5 text-[11px] font-medium text-muted-foreground"
                  >
                    {source.source_type}
                  </span>
                )
              )}
            </div>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <Button
            type="button"
            variant="ghost"
            size="icon"
            disabled={busy}
            aria-label="Complete"
            title="Mark done"
            onClick={() => onComplete(todo)}
          >
            <Check className="h-4 w-4" />
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label="More actions"
            onClick={() => setShowActions((v) => !v)}
          >
            <MoreHorizontal className="h-4 w-4" />
          </Button>
        </div>
      </div>

      {showActions && (
        <div className="mt-3 flex flex-wrap gap-2 border-t pt-3">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy}
            onClick={() => onSnooze(todo)}
          >
            <AlarmClock className="mr-1 h-3.5 w-3.5" />
            Snooze 1 day
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy}
            onClick={() => onDismiss(todo)}
          >
            <X className="mr-1 h-3.5 w-3.5" />
            Dismiss
          </Button>
        </div>
      )}
    </article>
  );
}
