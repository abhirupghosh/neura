"use client";

import { useMemo, useState, useCallback } from "react";
import { useRouter } from "next/navigation";
import { Bot, ChevronDown, LayoutGrid } from "lucide-react";
import type { LinearIssue, LinearWorkflowState } from "@/lib/types";
import {
  binAgentColumns,
  readColumnMode,
  useTeamBoard,
  useTeams,
  writeColumnMode,
  writeLastTeamId,
  type BoardIssueWithOverlay,
  type ColumnMode,
  type IssueOverlay,
  type TeamBoardIssueRow,
} from "@/lib/api/agent-orchestrator";
import { KanbanColumn } from "./kanban-column";
import {
  BoardInsightsBanner,
} from "./board-insights-banner";
import { computeInsights, relativeTime } from "./board-insights";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

interface TeamKanbanBoardProps {
  teamId: string;
  /**
   * Currently selected issue (drives the timeline drawer). Cards
   * **with** sub-issues bypass this state and navigate to
   * ``/tickets/[identifier]/board`` — only leaf cards open the drawer.
   */
  selectedIssueId?: string | null;
  /** Callback fired when a leaf card is clicked. */
  onSelectIssue?: (issueId: string | null) => void;
}

/**
 * Central per-team kanban surface. Lives at ``/teams/[teamId]/board``
 * and is the entry point reached from the sidebar "Boards" link via
 * the redirector at ``/board``.
 *
 * Differences from :class:`TicketKanbanBoard`:
 *
 * - The header carries a team-switcher dropdown (powered by
 *   ``useTeams``) rather than a single ticket identifier. Selecting a
 *   team navigates to ``/teams/{id}/board`` and persists the choice in
 *   localStorage.
 * - Cards render a "N sub-issues →" chip when ``child_count > 0``.
 *   Clicking such a card drills into ``/tickets/{identifier}/board``
 *   (the existing epic view). Cards without children open the
 *   timeline drawer in place — same pattern as the ticket board.
 * - No "View timeline" header button: this is a list view, not a
 *   single-ticket view.
 */
export function TeamKanbanBoard({
  teamId,
  selectedIssueId,
  onSelectIssue,
}: TeamKanbanBoardProps) {
  const router = useRouter();
  const { data: teamsData } = useTeams();
  const { data, error, isLoading } = useTeamBoard(teamId);

  const [columnMode, setColumnMode] = useState<ColumnMode>(() =>
    typeof window === "undefined" ? "linear_states" : readColumnMode()
  );

  const handleColumnModeChange = useCallback((next: ColumnMode) => {
    setColumnMode(next);
    writeColumnMode(next);
  }, []);

  const handleCardClick = useCallback(
    (issue: LinearIssue) => {
      // Find the row to read child_count — the column array drops
      // it on the floor so we look it up against the original
      // response.
      const row = data?.issues.find((r) => r.issue.id === issue.id);
      if (row && row.child_count > 0) {
        const drillTarget = issue.identifier || issue.id;
        router.push(`/tickets/${drillTarget}/board`);
        return;
      }
      onSelectIssue?.(issue.id);
    },
    [data, onSelectIssue, router]
  );

  const handleSwitchTeam = useCallback(
    (nextTeamId: string) => {
      if (nextTeamId === teamId) return;
      writeLastTeamId(nextTeamId);
      router.push(`/teams/${nextTeamId}/board`);
    },
    [router, teamId]
  );

  const rows = useMemo<BoardIssueWithOverlay[]>(() => {
    if (!data) return [];
    // Strip child_count for the shared row shape — the column code
    // doesn't need it. The handler above looks it back up by id.
    return data.issues.map((r) => ({ issue: r.issue, overlay: r.overlay }));
  }, [data]);

  const overlays = useMemo<Record<string, IssueOverlay>>(() => {
    const m: Record<string, IssueOverlay> = {};
    for (const row of rows) {
      m[row.issue.id] = row.overlay;
    }
    return m;
  }, [rows]);

  const childCounts = useMemo<Record<string, number>>(() => {
    const m: Record<string, number> = {};
    if (!data) return m;
    for (const r of data.issues) {
      m[r.issue.id] = r.child_count;
    }
    return m;
  }, [data]);

  const columns = useMemo<
    { state: LinearWorkflowState; issues: LinearIssue[] }[]
  >(() => {
    if (rows.length === 0) return [];
    if (columnMode === "linear_states") {
      const byState: Map<
        string,
        { state: LinearWorkflowState; issues: LinearIssue[] }
      > = new Map();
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
          {error ? "Error loading team" : "Team not found"}
        </h3>
        {error && (
          <p className="mt-1 text-sm text-muted-foreground">
            {error.message ?? "Failed to load team board"}
          </p>
        )}
      </div>
    );
  }

  const insights = computeInsights(rows);
  const teams = teamsData?.teams ?? [];

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="feel-tabular text-xs text-muted-foreground">
            {data.team.key || "Linear team"}
          </p>
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-semibold leading-tight text-balance">
              {data.team.name || data.team.id}
            </h2>
            <DropdownMenu>
              <DropdownMenuTrigger
                data-testid="team-board-switcher-trigger"
                className="inline-flex h-7 items-center gap-1 rounded-md border bg-background px-2 text-xs font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground"
                aria-label="Switch team"
              >
                Switch team
                <ChevronDown className="size-3" />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" data-testid="team-board-switcher-menu">
                <DropdownMenuLabel>Pick a team</DropdownMenuLabel>
                {teams.length === 0 && (
                  <DropdownMenuItem disabled>No cached teams</DropdownMenuItem>
                )}
                {teams.map((t) => (
                  <DropdownMenuItem
                    key={t.id}
                    onSelect={() => handleSwitchTeam(t.id)}
                    data-team-id={t.id}
                    aria-current={t.id === teamId ? "true" : undefined}
                  >
                    <span className="truncate">{t.name}</span>
                    <span className="feel-tabular ml-auto text-xs text-muted-foreground">
                      {t.issue_count}
                    </span>
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            <span className="feel-tabular">{data.issues.length}</span> root
            issue{data.issues.length === 1 ? "" : "s"}
            {insights.latestActivity && (
              <>
                {" · "}
                <span data-testid="team-board-latest-activity">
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
          <fieldset
            className="inline-flex rounded-md border bg-muted/40 p-0.5"
            data-testid="team-board-column-mode-toggle"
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

      <BoardInsightsBanner insights={insights} testid="team-board-insights" />

      <div className="flex gap-4 overflow-x-auto pb-4">
        {columns.map((col) => (
          <KanbanColumn
            key={col.state.id}
            state={col.state}
            issues={col.issues}
            onIssueClick={handleCardClick}
            overlays={overlays}
            selectedIssueId={selectedIssueId ?? null}
            childCounts={childCounts}
          />
        ))}
      </div>
    </div>
  );
}

function toLinearIssue(row: BoardIssueWithOverlay | TeamBoardIssueRow): LinearIssue {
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
