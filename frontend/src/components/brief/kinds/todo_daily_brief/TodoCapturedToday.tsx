"use client";

import { Sparkles } from "lucide-react";

import type { TodoCapturedTodayBlock } from "@/types/automations";

import { registerBlock } from "../../registry";
import { TodoItemRow } from "./TodoItemRow";

/**
 * ``todo_captured_today`` — items captured inside the lookback window. This
 * is the "what's new since yesterday" list; it renders nothing when nothing
 * was captured in the window.
 */
export function TodoCapturedToday({ block }: { block: TodoCapturedTodayBlock }) {
  if (block.items.length === 0) {
    return null;
  }
  return (
    <section
      data-testid="todo-captured-today"
      className="rounded-lg border bg-card p-4 shadow-sm"
    >
      <header className="flex items-center justify-between">
        <h3 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
          <Sparkles className="h-4 w-4 text-primary" aria-hidden />
          Captured today
        </h3>
        <span className="text-xs text-muted-foreground tabular-nums">
          {block.items.length}
          {block.truncated ? "+" : ""}
        </span>
      </header>
      <ul className="mt-2 divide-y divide-border/60">
        {block.items.map((item) => (
          <TodoItemRow key={item.todo_id || item.ordinal} item={item} />
        ))}
      </ul>
    </section>
  );
}

registerBlock<TodoCapturedTodayBlock>(
  "todo_daily_brief",
  1,
  "todo_daily_brief.todo_captured_today",
  TodoCapturedToday
);
