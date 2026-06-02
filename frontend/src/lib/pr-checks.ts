/**
 * Pure helpers for the PR-companion CI checks panel (NEURA-500 phase 8).
 *
 * The backend returns the raw GitHub check-runs list as-is. This module
 * concentrates all of the derived state — overall pill verdict, grouping
 * by check app, duration formatting — so the React layer stays a thin
 * shell over deterministic functions. Unit-tested in
 * ``__tests__/pr-checks.test.ts``.
 */

import type { CheckConclusion, PRCheckRun } from "@/lib/api/pr-diff";

// ---------------------------------------------------------------------------
// Conclusion ranking
// ---------------------------------------------------------------------------

/**
 * Ordered "worst first" — index 0 is the most severe verdict a group can
 * surface. We use this to derive a group-level conclusion from its rows
 * (e.g. one failing check in a 10-check GitHub Actions group should show
 * the whole group as failing).
 *
 * Rationale for ordering:
 * - ``failure`` and ``timed_out`` both block merge → tie for worst
 * - ``cancelled`` is blocking but operator-induced
 * - ``action_required`` blocks merge but is "fixable" (e.g. re-run)
 * - ``stale`` is degraded — checks ran against an older head SHA
 * - ``neutral`` and ``skipped`` are non-blocking informational verdicts
 * - ``success`` is the green path
 * - ``null`` means still running; ranked last so it only "wins" if there
 *   are no completed runs in the group
 */
const CONCLUSION_RANK: ReadonlyArray<CheckConclusion> = [
  "failure",
  "timed_out",
  "cancelled",
  "action_required",
  "stale",
  "neutral",
  "skipped",
  "success",
  null,
];

function conclusionSeverity(c: CheckConclusion): number {
  const idx = CONCLUSION_RANK.indexOf(c);
  return idx === -1 ? CONCLUSION_RANK.length : idx;
}

function worstConclusionFor(runs: PRCheckRun[]): CheckConclusion {
  if (runs.length === 0) return null;
  let worst: CheckConclusion = runs[0].conclusion;
  let worstScore = conclusionSeverity(worst);
  for (let i = 1; i < runs.length; i += 1) {
    const score = conclusionSeverity(runs[i].conclusion);
    if (score < worstScore) {
      worst = runs[i].conclusion;
      worstScore = score;
    }
  }
  return worst;
}

// ---------------------------------------------------------------------------
// Overall status
// ---------------------------------------------------------------------------

export type ChecksOverallStatus =
  | "passing"
  | "failing"
  | "pending"
  | "neutral"
  | "no_checks";

const FAILING_CONCLUSIONS: ReadonlyArray<CheckConclusion> = [
  "failure",
  "timed_out",
  "cancelled",
  "action_required",
];
const FAILING_CONCLUSION_SET = new Set<CheckConclusion>(FAILING_CONCLUSIONS);

function isFailingConclusion(conclusion: CheckConclusion): boolean {
  return FAILING_CONCLUSION_SET.has(conclusion);
}

/**
 * Verdict for the header pill. Order of precedence:
 *
 * 1. Empty list → ``no_checks``
 * 2. Any non-completed run → ``pending`` (live work takes priority over
 *    completed verdicts so the user sees "we're still running")
 * 3. Any failing conclusion → ``failing``
 * 4. Any ``success`` → ``passing`` (mixed neutral + success still passes;
 *    only when every run is neutral/skipped/null do we degrade to
 *    ``neutral`` — that's the case where nothing is gating but nothing
 *    explicitly succeeded either)
 * 5. Otherwise → ``neutral``
 */
export function computeOverallStatus(runs: PRCheckRun[]): ChecksOverallStatus {
  if (runs.length === 0) return "no_checks";
  if (runs.some((r) => r.status !== "completed")) return "pending";
  if (runs.some((r) => isFailingConclusion(r.conclusion))) return "failing";
  if (runs.some((r) => r.conclusion === "success")) return "passing";
  return "neutral";
}

// ---------------------------------------------------------------------------
// Grouping by check app
// ---------------------------------------------------------------------------

export interface CheckGroupSummary {
  success: number;
  failure: number;
  pending: number;
  neutral: number;
  total: number;
}

export interface CheckGroup {
  appSlug: string;
  appName: string;
  runs: PRCheckRun[];
  summary: CheckGroupSummary;
  worstConclusion: CheckConclusion;
}

function summarizeGroup(runs: PRCheckRun[]): CheckGroupSummary {
  const summary: CheckGroupSummary = {
    success: 0,
    failure: 0,
    pending: 0,
    neutral: 0,
    total: runs.length,
  };
  for (const run of runs) {
    if (run.status !== "completed") {
      summary.pending += 1;
      continue;
    }
    if (run.conclusion === "success") {
      summary.success += 1;
    } else if (isFailingConclusion(run.conclusion)) {
      summary.failure += 1;
    } else {
      // neutral, skipped, stale, null
      summary.neutral += 1;
    }
  }
  return summary;
}

/**
 * Group check-runs by their owning check app. Stable across re-renders:
 * groups are sorted with failing groups first (worst-conclusion ordering),
 * with alphabetical app-name as the tiebreaker so re-renders don't
 * reshuffle.
 *
 * Falls back through ``app.slug`` → ``app.name`` → ``"unknown"`` so legacy
 * check rows that surface without an ``app`` payload still group sanely.
 */
export function groupChecksByApp(runs: PRCheckRun[]): CheckGroup[] {
  const buckets = new Map<string, PRCheckRun[]>();
  for (const run of runs) {
    const key = run.app?.slug || run.app?.name || "unknown";
    const list = buckets.get(key);
    if (list) list.push(run);
    else buckets.set(key, [run]);
  }

  const groups: CheckGroup[] = [];
  for (const [key, bucket] of buckets) {
    const first = bucket[0];
    groups.push({
      appSlug: key,
      appName: first.app?.name || first.app?.slug || "Unknown",
      runs: bucket,
      summary: summarizeGroup(bucket),
      worstConclusion: worstConclusionFor(bucket),
    });
  }

  // Sort order: failing groups first, then pending, then passing, then
  // neutral. Within a severity bucket use alphabetical app name so renders
  // stay stable across SWR re-fetches.
  //
  // We can't sort by raw ``worstConclusion`` alone because an in-progress
  // run has ``conclusion: null``, which would rank a pending group below
  // a passing group. Resolve via the group-level overall status instead.
  const overallRank: Record<ChecksOverallStatus, number> = {
    failing: 0,
    pending: 1,
    passing: 2,
    neutral: 3,
    no_checks: 4,
  };
  groups.sort((a, b) => {
    const aRank = overallRank[computeOverallStatus(a.runs)];
    const bRank = overallRank[computeOverallStatus(b.runs)];
    if (aRank !== bRank) return aRank - bRank;
    return a.appName.localeCompare(b.appName);
  });
  return groups;
}

// ---------------------------------------------------------------------------
// Duration formatting
// ---------------------------------------------------------------------------

/**
 * Render an elapsed-time string between two ISO-8601 timestamps.
 *
 * Formats:
 * - sub-minute → ``"47s"``
 * - sub-hour   → ``"2m 47s"`` (seconds omitted when both whole minutes
 *   and zero seconds, to match GitHub's display)
 * - hour+      → ``"1h 5m"`` (seconds dropped)
 *
 * Returns ``null`` if either timestamp is missing, unparseable, or
 * negative (clock skew between GitHub's started_at and completed_at).
 */
export function formatCheckDuration(
  startedAt: string | null,
  completedAt: string | null
): string | null {
  if (!startedAt || !completedAt) return null;
  const start = Date.parse(startedAt);
  const end = Date.parse(completedAt);
  if (!Number.isFinite(start) || !Number.isFinite(end)) return null;
  const totalSeconds = Math.round((end - start) / 1000);
  if (totalSeconds < 0) return null;
  if (totalSeconds < 60) return `${totalSeconds}s`;
  const totalMinutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  if (totalMinutes < 60) {
    return seconds === 0 ? `${totalMinutes}m` : `${totalMinutes}m ${seconds}s`;
  }
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  return `${hours}h ${minutes}m`;
}
