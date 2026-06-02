import type { BoardIssueWithOverlay } from "@/lib/api/agent-orchestrator";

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
  if (!iso) return "-";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "-";
  const seconds = Math.max(0, Math.floor((Date.now() - then) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}
