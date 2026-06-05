"use client";

import {
  Bot,
  Database,
  FolderGit2,
  HelpCircle,
  ListChecks,
  MessageSquareText,
  ScrollText,
} from "lucide-react";
import type { BoardInsights } from "./board-insights";

/**
 * Aggregated six-tile insights banner shared by the ticket-scoped
 * (``/tickets/[ticketId]/board``) and team-scoped
 * (``/teams/[teamId]/board``) kanban surfaces.
 *
 * Extracted from ``ticket-kanban-board.tsx`` so the team-board can
 * reuse the same visual contract without copy-paste drift — the six
 * tiles are deliberately uniform across surfaces because the user
 * mental-model ("how many cards are hot right now?") is the same.
 *
 * The component is data-driven from a flat ``rows`` list rather than
 * a pre-computed ``BoardInsights`` shape so each caller can pass its
 * own row list (parent + sub-issues vs all-team-roots) without first
 * lifting an intermediate state. The reduce is O(rows) — cheap even
 * for the largest team-board we expect (~500 issues).
 */

interface InsightTileProps {
  label: string;
  value: number | string;
  icon: React.ReactNode;
  emphasis?: "default" | "warn" | "info";
  testid?: string;
}

function InsightTile({
  label,
  value,
  icon,
  emphasis = "default",
  testid,
}: InsightTileProps) {
  const ring =
    emphasis === "warn"
      ? "border-surface-warning-border bg-surface-warning"
      : emphasis === "info"
        ? "border-surface-info-border bg-surface-info"
        : "border-border bg-card";
  return (
    <div
      className={`feel-lift flex items-center gap-3 rounded-lg border px-3 py-2 ${ring}`}
      data-testid={testid}
    >
      <div className="flex size-7 items-center justify-center rounded-md bg-muted/50 text-muted-foreground">
        {icon}
      </div>
      <div className="min-w-0">
        <p className="text-[10px] uppercase tracking-wider text-muted-foreground">
          {label}
        </p>
        <p className="feel-tabular text-base font-semibold leading-tight">{value}</p>
      </div>
    </div>
  );
}

export interface BoardInsightsBannerProps {
  insights: BoardInsights;
  /**
   * Override the wrapper ``data-testid``. Defaults to
   * ``ticket-board-insights`` so the existing ticket-board snapshots
   * keep passing; the team-board surface passes
   * ``team-board-insights``.
   */
  testid?: string;
}

export function BoardInsightsBanner({
  insights,
  testid = "ticket-board-insights",
}: BoardInsightsBannerProps) {
  return (
    <div className="space-y-1">
      <div
        className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6"
        data-testid={testid}
      >
        <InsightTile
          label="Tickets"
          value={insights.totalIssues}
          icon={<ListChecks className="size-3.5" />}
          testid="insight-tickets"
        />
        <InsightTile
          label="Active claims"
          value={insights.activeClaims}
          icon={<Bot className="size-3.5" />}
          emphasis={insights.activeClaims > 0 ? "info" : "default"}
          testid="insight-active-claims"
        />
        <InsightTile
          label="In progress"
          value={insights.inProgress}
          icon={<MessageSquareText className="size-3.5" />}
          testid="insight-in-progress"
        />
        <InsightTile
          label="Open questions"
          value={insights.openQuestions}
          icon={<HelpCircle className="size-3.5" />}
          emphasis={insights.openQuestions > 0 ? "warn" : "default"}
          testid="insight-open-questions"
        />
        <InsightTile
          label="Recent learnings"
          value={insights.recentLearnings}
          icon={<ScrollText className="size-3.5" />}
          testid="insight-recent-learnings"
        />
        <InsightTile
          label="Linked repos"
          value={insights.linkedRepos}
          icon={<FolderGit2 className="size-3.5" />}
          testid="insight-linked-repos"
        />
      </div>
      <p
        className="flex items-center gap-1.5 text-[10px] uppercase tracking-wider text-muted-foreground"
        data-testid="insights-source-footer"
        title="Counts are computed from agent_orchestrator.* Postgres tables (SoT)."
      >
        <Database className="size-3" />
        <span>
          source:{" "}
          <span className="feel-tabular">agent_orchestrator.* Postgres</span>
        </span>
      </p>
    </div>
  );
}
