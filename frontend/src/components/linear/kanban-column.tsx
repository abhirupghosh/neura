"use client";

import type { LinearIssueSummary, LinearWorkflowState } from "@/lib/types";
import type { IssueOverlay } from "@/lib/api/agent-orchestrator";
import { KanbanCard } from "./kanban-card";

interface KanbanColumnProps<TIssue extends LinearIssueSummary> {
  state: LinearWorkflowState;
  issues: TIssue[];
  onIssueClick?: (issue: TIssue) => void;
  onDrop?: (issueId: string, stateId: string) => void;
  /**
   * When true the column expands to fill its parent (used by the mobile
   * snap-carousel where each column owns one viewport-width slot). When
   * false (default) it keeps its desktop fixed width of `w-72`.
   */
  fullWidth?: boolean;
  /**
   * Optional ``id -> overlay`` map injected by the agent-activity view.
   * When present the per-card overlay badges render below the title;
   * absent or missing-for-this-issue means the legacy compact card.
   */
  overlays?: Record<string, IssueOverlay>;
  /**
   * When set, the matching card renders an ``aria-selected`` /
   * data-attribute marker so the parent can visually highlight the
   * currently-open ticket in the timeline drawer.
   */
  selectedIssueId?: string | null;
  /**
   * Optional ``id -> child_count`` map. When > 0 the card renders the
   * "N sub-issues →" affordance and the team-board click router drills
   * into ``/tickets/{identifier}/board`` instead of opening the
   * timeline drawer.
   */
  childCounts?: Record<string, number>;
  total?: number;
}

function handleKanbanColumnDragOver(e: React.DragEvent) {
  e.preventDefault();
  e.currentTarget.classList.add("bg-accent/50");
}

function handleKanbanColumnDragLeave(e: React.DragEvent) {
  e.currentTarget.classList.remove("bg-accent/50");
}

export function KanbanColumn<TIssue extends LinearIssueSummary>({
  state,
  issues,
  onIssueClick,
  onDrop,
  fullWidth = false,
  overlays,
  selectedIssueId,
  childCounts,
  total,
}: KanbanColumnProps<TIssue>) {
  const visibleCount = issues.length;
  const totalCount = total ?? visibleCount;
  const countLabel =
    totalCount > visibleCount ? `${visibleCount}/${totalCount}` : String(visibleCount);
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
      className={`flex shrink-0 flex-col rounded-lg border bg-muted/30 transition-colors ${
        fullWidth ? "w-full" : "w-72"
      }`}
      data-testid="kanban-column"
      data-column-id={state.id}
      onDragOver={handleKanbanColumnDragOver}
      onDragLeave={handleKanbanColumnDragLeave}
      onDrop={handleDrop}
    >
      <div className="flex items-center gap-2 px-3 py-2 border-b">
        {state.color && (
          <div
            className="size-2.5 rounded-full"
            style={{ backgroundColor: state.color }}
          />
        )}
        <span className="text-sm font-medium">{state.name}</span>
        <span className="feel-tabular ml-auto text-xs text-muted-foreground">
          {countLabel}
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
              overlay={overlays?.[issue.id]}
              isSelected={selectedIssueId === issue.id}
              childCount={childCounts?.[issue.id] ?? 0}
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
