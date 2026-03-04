"use client";

import type { LinearIssue, LinearWorkflowState } from "@/lib/types";
import { KanbanCard } from "./kanban-card";

interface KanbanColumnProps {
  state: LinearWorkflowState;
  issues: LinearIssue[];
  onIssueClick?: (issue: LinearIssue) => void;
  onDrop?: (issueId: string, stateId: string) => void;
}

export function KanbanColumn({
  state,
  issues,
  onIssueClick,
  onDrop,
}: KanbanColumnProps) {
  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    e.currentTarget.classList.add("bg-accent/50");
  };

  const handleDragLeave = (e: React.DragEvent) => {
    e.currentTarget.classList.remove("bg-accent/50");
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    e.currentTarget.classList.remove("bg-accent/50");
    const issueId = e.dataTransfer.getData("text/plain");
    if (issueId && onDrop) {
      onDrop(issueId, state.id);
    }
  };

  return (
    <div
      className="flex w-72 shrink-0 flex-col rounded-lg border bg-muted/30 transition-colors"
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
    >
      <div className="flex items-center gap-2 px-3 py-2 border-b">
        {state.color && (
          <div
            className="h-2.5 w-2.5 rounded-full"
            style={{ backgroundColor: state.color }}
          />
        )}
        <span className="text-sm font-medium">{state.name}</span>
        <span className="ml-auto text-xs text-muted-foreground">
          {issues.length}
        </span>
      </div>
      <div className="flex-1 space-y-2 overflow-y-auto p-2">
        {issues.map((issue) => (
          <div
            key={issue.id}
            draggable
            onDragStart={(e) => {
              e.dataTransfer.setData("text/plain", issue.id);
            }}
          >
            <KanbanCard
              issue={issue}
              onClick={() => onIssueClick?.(issue)}
            />
          </div>
        ))}
        {issues.length === 0 && (
          <div className="py-8 text-center text-xs text-muted-foreground">
            No issues
          </div>
        )}
      </div>
    </div>
  );
}
