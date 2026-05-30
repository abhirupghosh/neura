"use client";

import type { TodoOpenListBlock } from "@/types/automations";

import { registerBlock } from "../../registry";
import { TodoItemRow } from "./TodoItemRow";

/**
 * ``todo_open_list`` — every live commitment, priority-ordered by the
 * backend. Renders nothing when there are no open items so a clear day
 * shows just the summary card.
 */
export function TodoOpenList({ block }: { block: TodoOpenListBlock }) {
  if (block.items.length === 0) {
    return null;
  }
  return (
    <section
      data-testid="todo-open-list"
      className="rounded-lg border bg-card p-4 shadow-sm"
    >
      <header className="flex items-center justify-between">
        <h3 className="text-sm font-semibold text-foreground">Open</h3>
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
      {block.truncated && (
        <p className="mt-2 text-xs text-muted-foreground">
          Showing the top items — reply to act on these or open the full list.
        </p>
      )}
    </section>
  );
}

registerBlock<TodoOpenListBlock>(
  "todo_daily_brief",
  1,
  "todo_daily_brief.todo_open_list",
  TodoOpenList
);
