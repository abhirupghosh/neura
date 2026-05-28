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
import type { BoardIssueWithOverlay } from "@/lib/api/agent-orchestrator";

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

export interface BoardInsights {
  totalIssues: number;
  activeClaims: number;
  inProgress: number;
  openQuestions: number;
  recentLearnings: number;
  linkedRepos: number;
  latestActivity: string | null;
}

export function computeInsights(rows: BoardIssueWithOverlay[]): BoardInsights {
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
      if (
        !latestActivity ||
        new Date(c).getTime() > new Date(latestActivity).getTime()
      ) {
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

export function relativeTime(iso: string | null): string {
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
      ? "border-amber-500/30 bg-amber-500/5"
      : emphasis === "info"
        ? "border-sky-500/30 bg-sky-500/5"
        : "border-border bg-card";
  return (
    <div
      className={`feel-lift flex items-center gap-3 rounded-lg border px-3 py-2 ${ring}`}
      data-testid={testid}
    >
      <div className="flex h-7 w-7 items-center justify-center rounded-md bg-muted/50 text-muted-foreground">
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
      <p
        className="flex items-center gap-1.5 text-[10px] uppercase tracking-wider text-muted-foreground"
        data-testid="insights-source-footer"
        title="Counts are computed from agent_orchestrator.* Postgres tables (SoT)."
      >
        <Database className="h-3 w-3" />
        <span>
          source:{" "}
          <span className="feel-tabular">agent_orchestrator.* Postgres</span>
        </span>
      </p>
    </div>
  );
}
