"use client";

import { useMemo, useState, useCallback } from "react";
import {
  Bot,
  FolderGit2,
  HelpCircle,
  LayoutGrid,
  ListChecks,
  MessageSquareText,
  ScrollText,
} from "lucide-react";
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

interface TicketKanbanBoardProps {
  ticketId: string;
  /** Currently selected issue (drives the timeline drawer). Null = closed. */
  selectedIssueId?: string | null;
  /** Callback fired when a card is clicked or the timeline button is pressed. */
  onSelectIssue?: (issueId: string | null) => void;
}

interface BoardInsights {
  totalIssues: number;
  activeClaims: number;
  inProgress: number;
  openQuestions: number;
  recentLearnings: number;
  linkedRepos: number;
  latestActivity: string | null;
}

function computeInsights(rows: BoardIssueWithOverlay[]): BoardInsights {
  let activeClaims = 0;
  let inProgress = 0;
  let openQuestions = 0;
  let recentLearnings = 0;
  const repoSet = new Set<string>();
  let latestActivity: string | null = null;
  for (const r of rows) {
    const o = r.overlay;
    if (o.claim.status === "claimed") activeClaims += 1;
    if (o.claim.status === "claimed" && o.latest_progress) inProgress += 1;
    openQuestions += o.open_questions_count ?? 0;
    recentLearnings += o.recent_learnings_count ?? 0;
    for (const repo of o.linked_repos ?? []) repoSet.add(repo);
    const candidates = [
      o.latest_progress?.created_at,
      o.claim.last_heartbeat_at,
      o.claim.claimed_at,
    ].filter((x): x is string => Boolean(x));
    for (const c of candidates) {
      if (!latestActivity || new Date(c).getTime() > new Date(latestActivity).getTime()) {
        latestActivity = c;
      }
    }
  }
  return {
    totalIssues: rows.length,
    activeClaims,
    inProgress,
    openQuestions,
    recentLearnings,
    linkedRepos: repoSet.size,
    latestActivity,
  };
}

function relativeTime(iso: string | null): string {
  if (!iso) return "—";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "—";
  const seconds = Math.max(0, Math.floor((Date.now() - then) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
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
        <div className="h-8 w-8 animate-spin rounded-full border-4 border-primary border-t-transparent" />
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <h3 className="text-lg font-medium text-red-600">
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
          <p className="text-xs text-muted-foreground">
            {data.parent.issue.identifier}
          </p>
          <h2 className="text-lg font-semibold leading-tight">
            {data.parent.issue.title || data.parent.issue.identifier}
          </h2>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {data.sub_issues.length} sub-issue
            {data.sub_issues.length === 1 ? "" : "s"}
            {insights.latestActivity && (
              <>
                {" · "}
                <span data-testid="ticket-board-latest-activity">
                  last activity {relativeTime(insights.latestActivity)}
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
            <ScrollText className="h-3.5 w-3.5" />
            View timeline
          </button>
          <div
            className="inline-flex rounded-md border bg-muted/40 p-0.5"
            role="group"
            aria-label="Board column mode"
            data-testid="ticket-board-column-mode-toggle"
          >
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
            <LayoutGrid className="h-3.5 w-3.5" />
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
            <Bot className="h-3.5 w-3.5" />
            Agents
          </button>
          </div>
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

interface InsightTileProps {
  label: string;
  value: number | string;
  icon: React.ReactNode;
  emphasis?: "default" | "warn" | "info";
  testid?: string;
}

function InsightTile({ label, value, icon, emphasis = "default", testid }: InsightTileProps) {
  const ring =
    emphasis === "warn"
      ? "border-amber-500/30 bg-amber-500/5"
      : emphasis === "info"
        ? "border-sky-500/30 bg-sky-500/5"
        : "border-border bg-card";
  return (
    <div
      className={`flex items-center gap-3 rounded-md border px-3 py-2 ${ring}`}
      data-testid={testid}
    >
      <div className="flex h-7 w-7 items-center justify-center rounded-md bg-muted/50 text-muted-foreground">
        {icon}
      </div>
      <div className="min-w-0">
        <p className="text-[10px] uppercase tracking-wider text-muted-foreground">
          {label}
        </p>
        <p className="text-base font-semibold leading-tight">{value}</p>
      </div>
    </div>
  );
}

function BoardInsightsBanner({ insights }: { insights: BoardInsights }) {
  return (
    <div
      className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6"
      data-testid="ticket-board-insights"
    >
      <InsightTile
        label="Tickets"
        value={insights.totalIssues}
        icon={<ListChecks className="h-3.5 w-3.5" />}
        testid="insight-tickets"
      />
      <InsightTile
        label="Active claims"
        value={insights.activeClaims}
        icon={<Bot className="h-3.5 w-3.5" />}
        emphasis={insights.activeClaims > 0 ? "info" : "default"}
        testid="insight-active-claims"
      />
      <InsightTile
        label="In progress"
        value={insights.inProgress}
        icon={<MessageSquareText className="h-3.5 w-3.5" />}
        testid="insight-in-progress"
      />
      <InsightTile
        label="Open questions"
        value={insights.openQuestions}
        icon={<HelpCircle className="h-3.5 w-3.5" />}
        emphasis={insights.openQuestions > 0 ? "warn" : "default"}
        testid="insight-open-questions"
      />
      <InsightTile
        label="Recent learnings"
        value={insights.recentLearnings}
        icon={<ScrollText className="h-3.5 w-3.5" />}
        testid="insight-recent-learnings"
      />
      <InsightTile
        label="Linked repos"
        value={insights.linkedRepos}
        icon={<FolderGit2 className="h-3.5 w-3.5" />}
        testid="insight-linked-repos"
      />
    </div>
  );
}

function toLinearIssue(row: BoardIssueWithOverlay): LinearIssue {
  const i = row.issue;
  return {
    id: i.id,
    identifier: i.identifier,
    title: i.title,
    description: i.description,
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
