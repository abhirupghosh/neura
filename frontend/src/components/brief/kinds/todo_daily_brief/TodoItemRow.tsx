"use client";

import { CalendarClock } from "lucide-react";

import type { TodoBriefItem } from "@/types/automations";
import { cn } from "@/lib/utils";

/**
 * One to-do row shared by the three list blocks (open / overdue /
 * captured-today). The leading ``#ordinal`` chip is the reply-to-act
 * affordance: because each brief is a Chat with the to-do MCP write tools
 * granted, the user acts by replying in natural language ("done #1, snooze
 * #2 to Friday") and the chat agent executes — so the card's job is to make
 * the ordinal the user types unmistakable, not to expose its own buttons
 * (the GitHub ship brief blocks are display-only for the same reason).
 *
 * ``overdue`` tints the due chip so the eye catches a missed deadline without
 * a separate icon set.
 */
export function TodoItemRow({
  item,
  overdue = false,
}: {
  item: TodoBriefItem;
  overdue?: boolean;
}) {
  const due = item.due_at ? new Date(item.due_at) : null;

  return (
    <li
      data-testid="todo-brief-item"
      data-ordinal={item.ordinal}
      className="flex items-start gap-3 py-2"
    >
      <span
        aria-hidden
        className="mt-0.5 inline-flex h-5 min-w-[1.5rem] shrink-0 items-center justify-center rounded-full bg-muted px-1.5 text-[11px] font-medium tabular-nums text-muted-foreground"
      >
        #{item.ordinal}
      </span>
      <div className="min-w-0 flex-1">
        {/* Rule 10: text-pretty avoids a single-word orphan on the wrapped
            to-do title. */}
        <p className="feel-pretty text-sm leading-snug text-foreground">
          {item.title}
        </p>
        {due && (
          <p
            className={cn(
              // Rule 9: tabular-nums keeps the due date from reflowing the row.
              "feel-tabular mt-0.5 flex items-center gap-1 text-xs",
              overdue ? "text-rose-600 dark:text-rose-400" : "text-muted-foreground"
            )}
          >
            <CalendarClock className="h-3 w-3" aria-hidden />
            <time dateTime={due.toISOString()} title={due.toLocaleString()}>
              {overdue ? "overdue — due " : "due "}
              {due.toLocaleDateString(undefined, {
                month: "short",
                day: "numeric",
              })}
            </time>
            {item.due_is_inferred && (
              <span className="text-muted-foreground/70">(inferred)</span>
            )}
          </p>
        )}
      </div>
    </li>
  );
}
