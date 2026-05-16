"use client";

import type { LinearIssue } from "@/lib/types";
import { IssuePriorityIcon } from "./issue-priority-icon";

interface KanbanCardProps {
  issue: LinearIssue;
  onClick?: () => void;
}

export function KanbanCard({ issue, onClick }: KanbanCardProps) {
  const labels = (() => {
    if (!issue.labels_json) return [];
    try {
      return JSON.parse(issue.labels_json) as { id: string; name: string; color: string }[];
    } catch {
      return [];
    }
  })();

  return (
    <div
      className="min-h-[44px] cursor-pointer rounded-md border bg-card p-3 shadow-sm transition-shadow hover:shadow-md active:bg-accent/40"
      role="button"
      tabIndex={0}
      data-testid="kanban-card"
      data-issue-id={issue.id}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onClick?.();
        }
      }}
      onClick={onClick}
    >
      <div className="flex items-start gap-2">
        <IssuePriorityIcon priority={issue.priority} />
        <div className="flex-1 min-w-0">
          <p className="text-xs text-muted-foreground">{issue.identifier}</p>
          <p className="text-sm font-medium leading-snug mt-0.5">
            {issue.title}
          </p>
        </div>
      </div>

      <div className="mt-2 flex items-center gap-2 flex-wrap">
        {labels.map(
          (label) => (
            <span
              key={label.id}
              className="inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium"
              style={{
                backgroundColor: label.color ? `${label.color}20` : undefined,
                color: label.color || undefined,
              }}
            >
              {label.name}
            </span>
          )
        )}
      </div>

      {issue.assignee_name && (
        <div className="mt-2 flex items-center gap-1.5">
          <div className="flex h-5 w-5 items-center justify-center rounded-full bg-muted text-[10px] font-medium">
            {issue.assignee_name
              .split(" ")
              .map((n) => n[0])
              .join("")
              .toUpperCase()
              .slice(0, 2)}
          </div>
          <span className="text-xs text-muted-foreground">
            {issue.assignee_name}
          </span>
        </div>
      )}
    </div>
  );
}
