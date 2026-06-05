"use client";

import { useMemo, useState, useCallback } from "react";
import { Bot, LayoutGrid, ScrollText } from "lucide-react";
import type { LinearIssue, LinearWorkflowState } from "@/lib/types";
import {
  binAgentColumns,
  readColumnMode,
  useTicketAgentBoard,
  writeColumnMode,
  type BoardIssueWithOverlay,
  type ColumnMode,
  type IssueOverlay,
} from "@/lib/api/agent-orchestrator";
import { KanbanColumn } from "./kanban-column";
import {
  BoardInsightsBanner,
} from "./board-insights-banner";
import { computeInsights, relativeTime } from "./board-insights";

interface TicketKanbanBoardProps {
  ticketId: string;
  /** Currently selected issue (drives the timeline drawer). Null = closed. */
  selectedIssueId?: string | null;
  /** Callback fired when a card is clicked or the timeline button is pressed. */
  onSelectIssue?: (issueId: string | null) => void;
}

/**
 * Variant of ``KanbanBoard`` that renders a parent Linear ticket and its
 * sub-issues, with the same five-column "Agent activity" view + toggle
 * as the project board. Data comes from
 * ``/api/proxy/tickets/{ticketId}/board``.
 *
 * Drag-to-move and the create-issue dialog are intentionally omitted in
 * this view — sub-issue creation lives in Linear's own UI for now. The
 * page is read-only.
 */
export function TicketKanbanBoard({
  ticketId,
  selectedIssueId,
  onSelectIssue,
}: TicketKanbanBoardProps) {
  const { data, error, isLoading } = useTicketAgentBoard(ticketId);
  // Lazy-init from localStorage so the first render already shows the
  // user's persisted choice. Guard against SSR by checking the global
  // ``window`` inside the initializer — ``readColumnMode`` is also
  // SSR-safe but the lazy form keeps the bundle shape obvious.
  const [columnMode, setColumnMode] = useState<ColumnMode>(() =>
    typeof window === "undefined" ? "linear_states" : readColumnMode()
  );

  const handleColumnModeChange = useCallback((next: ColumnMode) => {
    setColumnMode(next);
    writeColumnMode(next);
  }, []);

  const handleCardClick = useCallback(
    (issue: LinearIssue) => {
      onSelectIssue?.(issue.id);
    },
    [onSelectIssue]
  );

  // Flatten parent + sub-issues into one row list — the parent always
  // appears first so the agent-activity bin sees it before any child.
  const rows = useMemo<BoardIssueWithOverlay[]>(() => {
    if (!data) return [];
    return [data.parent, ...data.sub_issues];
  }, [data]);

  const overlays = useMemo<Record<string, IssueOverlay>>(() => {
    const m: Record<string, IssueOverlay> = {};
    for (const row of rows) {
      m[row.issue.id] = row.overlay;
    }
    return m;
  }, [rows]);

  const columns = useMemo<
    { state: LinearWorkflowState; issues: LinearIssue[] }[]
  >(() => {
    if (rows.length === 0) return [];
    if (columnMode === "linear_states") {
      // Group by Linear state — fall back to one giant column if every
      // issue is in the same state, which is the common case for an
      // epic+sub-issue scope.
      const byState: Map<string, { state: LinearWorkflowState; issues: LinearIssue[] }> =
        new Map();
      for (const r of rows) {
        const key = r.issue.state_id || "no-state";
        if (!byState.has(key)) {
          byState.set(key, {
            state: {
              id: key,
              name: r.issue.state_name || "No state",
              type: r.issue.state_type || "",
              position: byState.size,
              color: "#94a3b8",
            },
            issues: [],
          });
        }
        byState.get(key)!.issues.push(toLinearIssue(r));
      }
      return Array.from(byState.values());
    }
    return binAgentColumns(rows).map((c, i) => ({
      state: {
        id: c.id,
        name: c.name,
        type: "agent_activity",
        position: i,
        color: c.color,
      },
      issues: c.issues.map(toLinearIssue),
    }));
  }, [rows, columnMode]);

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="size-8 animate-spin rounded-full border-4 border-primary border-t-transparent" />
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <h3 className="text-lg font-medium text-surface-error-foreground">
          {error ? "Error loading ticket" : "Ticket not found"}
        </h3>
        {error && (
          <p className="mt-1 text-sm text-muted-foreground">
            {error.message ?? "Failed to load ticket board"}
          </p>
        )}
      </div>
    );
  }

  const insights = computeInsights(rows);

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="feel-tabular text-xs text-muted-foreground">
            {data.parent.issue.identifier}
          </p>
          <h2 className="text-lg font-semibold leading-tight text-balance">
            {data.parent.issue.title || data.parent.issue.identifier}
          </h2>
          <p className="mt-0.5 text-xs text-muted-foreground">
            <span className="feel-tabular">{data.sub_issues.length}</span>{" "}
            sub-issue{data.sub_issues.length === 1 ? "" : "s"}
            {insights.latestActivity && (
              <>
                {" · "}
                <span data-testid="ticket-board-latest-activity">
                  last activity{" "}
                  <span className="feel-tabular">
                    {relativeTime(insights.latestActivity)}
                  </span>
                </span>
              </>
            )}
          </p>
        </div>
        <div className="flex flex-shrink-0 items-center gap-2">
          <button
            type="button"
            onClick={() => onSelectIssue?.(ticketId)}
            data-testid="ticket-board-view-timeline"
            className="inline-flex h-8 items-center gap-1.5 rounded-md border bg-background px-3 text-xs font-medium text-foreground transition-colors hover:bg-accent hover:text-accent-foreground"
            aria-label="View timeline for this ticket"
          >
            <ScrollText className="size-3.5" />
            View timeline
          </button>
          <fieldset
            className="inline-flex rounded-md border bg-muted/40 p-0.5"
            data-testid="ticket-board-column-mode-toggle"
          >
            <legend className="sr-only">Board column mode</legend>
            <button
              type="button"
              onClick={() => handleColumnModeChange("linear_states")}
              data-active={columnMode === "linear_states"}
              aria-pressed={columnMode === "linear_states"}
              className={`flex h-8 items-center gap-1.5 rounded px-2 text-xs font-medium transition-colors ${
                columnMode === "linear_states"
                  ? "bg-background text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <LayoutGrid className="size-3.5" />
              Linear
            </button>
            <button
              type="button"
              onClick={() => handleColumnModeChange("agent_activity")}
              data-active={columnMode === "agent_activity"}
              aria-pressed={columnMode === "agent_activity"}
              className={`flex h-8 items-center gap-1.5 rounded px-2 text-xs font-medium transition-colors ${
                columnMode === "agent_activity"
                  ? "bg-background text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <Bot className="size-3.5" />
              Agents
            </button>
          </fieldset>
        </div>
      </div>

      <BoardInsightsBanner insights={insights} />

      <div className="flex gap-4 overflow-x-auto pb-4">
        {columns.map((col) => (
          <KanbanColumn
            key={col.state.id}
            state={col.state}
            issues={col.issues}
            onIssueClick={handleCardClick}
            overlays={overlays}
            selectedIssueId={selectedIssueId ?? null}
          />
        ))}
      </div>
    </div>
  );
}

function toLinearIssue(row: BoardIssueWithOverlay): LinearIssue {
  const i = row.issue;
  return {
    id: i.id,
    identifier: i.identifier,
    title: i.title,
    description: i.description ?? null,
    state_id: i.state_id,
    state_name: i.state_name,
    state_type: i.state_type,
    assignee_id: i.assignee_id,
    assignee_name: i.assignee_name,
    priority: i.priority,
    project_id: i.project_id,
    team_id: i.team_id,
    labels_json: i.labels_json,
    url: i.url,
    sort_order: i.sort_order,
    created_at: i.created_at,
    updated_at: i.updated_at,
  };
}
