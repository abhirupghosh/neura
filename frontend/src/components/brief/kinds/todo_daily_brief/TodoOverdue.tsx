"use client";

import { AlarmClock } from "lucide-react";

import type { TodoOverdueBlock } from "@/types/automations";

import { registerBlock } from "../../registry";
import { TodoItemRow } from "./TodoItemRow";

/**
 * ``todo_overdue`` — the subset of open items whose ``due_at`` is already in
 * the past. Given a subtle destructive-tinted ring so a missed deadline
 * stands out from the open list. Renders nothing when there is nothing
 * overdue (the common, good case).
 */
export function TodoOverdue({ block }: { block: TodoOverdueBlock }) {
  if (block.items.length === 0) {
    return null;
  }
  return (
    <section
      data-testid="todo-overdue"
      className="rounded-xl border bg-card p-4 shadow-sm ring-1 ring-destructive/30"
    >
      <header className="flex items-center justify-between">
        <h3 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
          <AlarmClock className="h-4 w-4 text-rose-600 dark:text-rose-400" aria-hidden />
          Overdue
        </h3>
        <span className="text-xs text-muted-foreground tabular-nums">
          {block.items.length}
          {block.truncated ? "+" : ""}
        </span>
      </header>
      <ul className="mt-2 divide-y divide-border/60">
        {block.items.map((item) => (
          <TodoItemRow key={item.todo_id || item.ordinal} item={item} overdue />
        ))}
      </ul>
    </section>
  );
}

registerBlock<TodoOverdueBlock>(
  "todo_daily_brief",
  1,
  "todo_daily_brief.todo_overdue",
  TodoOverdue
);
