/**
 * Merge verdict for a reviewed PR: Blocked, Ready, Reviewing or Not reviewed.
 *
 * Pure so the inbox row, the queue and the Overview header all agree, and so
 * the rule is unit-tested in one place. Inputs come from either the inbox
 * endpoint (counts) or the panel (findings); see `verdictInputFromPanel`.
 */
import type {
  ReviewInboxItem,
  ReviewPanelFinding,
  ReviewPanelResponse,
  ReviewSeverity,
} from "@/lib/api/reviews";

export type VerdictKind = "blocked" | "ready" | "reviewing" | "stale" | "unreviewed";

export const SEVERITIES: readonly ReviewSeverity[] = ["P0", "P1", "P2", "P3"];

/** A score below this blocks the merge even with no open blocking finding. */
export const READY_MIN_SCORE = 4;

import { ACTIVE_JOB_STATUSES, isUnresolvedStatus } from "@/components/pr-companion/review/review-format";

const ACTIVE_RUN = new Set(["queued", "running"]);
const FINISHED_RUN = new Set(["completed", "degraded"]);

export interface VerdictInput {
  runStatus: string | null;
  runStatusReason?: string | null;
  jobActive: boolean;
  score: number | null;
  openCounts: Record<ReviewSeverity, number>;
  openTotal: number;
  blockingCount: number;
  reviewCount: number;
  /** Head the latest run reviewed. */
  runHeadSha?: string | null;
  /** The PR's current head (GitHub cache); unknown means "assume current". */
  prHeadSha?: string | null;
}

export interface Verdict {
  kind: VerdictKind;
  /** Header label: "Blocked", "Ready to merge", "Reviewing", "Not reviewed". */
  label: string;
  /** Short status for a list row: "Issues to fix", "Low confidence", ... */
  short: string;
  /** One line: "confidence 3/5 · 7 open issues (P1 ×6, P2 ×1) · reviewed 5 times". */
  reason: string;
}

export function isUnresolved(finding: Pick<ReviewPanelFinding, "status">): boolean {
  return isUnresolvedStatus(finding.status);
}

export function emptyCounts(): Record<ReviewSeverity, number> {
  return { P0: 0, P1: 0, P2: 0, P3: 0 };
}

export function verdictInputFromInbox(item: ReviewInboxItem): VerdictInput {
  return {
    runStatus: item.run_status,
    runStatusReason: item.run_status_reason,
    jobActive: item.job_active,
    score: item.score,
    openCounts: { ...emptyCounts(), ...item.open_counts },
    openTotal: item.open_total,
    blockingCount: item.blocking_count,
    reviewCount: item.review_count,
    runHeadSha: item.head_sha,
    prHeadSha: item.pr_head_sha ?? null,
  };
}

export function verdictInputFromPanel(panel: ReviewPanelResponse): VerdictInput {
  const counts = emptyCounts();
  let total = 0;
  let blocking = 0;
  for (const f of panel.findings) {
    if (!isUnresolved(f)) continue;
    total += 1;
    if (f.blocking) blocking += 1;
    if (f.severity in counts) counts[f.severity as ReviewSeverity] += 1;
  }
  return {
    runStatus: panel.run?.status ?? null,
    runStatusReason: panel.run?.status_reason ?? null,
    jobActive: panel.jobs.some((j) => j.kind === "review" && ACTIVE_JOB_STATUSES.has(j.status)),
    score: panel.run?.score ?? null,
    openCounts: counts,
    openTotal: total,
    blockingCount: blocking,
    reviewCount: panel.review_count ?? 0,
    runHeadSha: panel.run?.head_sha ?? null,
    prHeadSha: panel.pr?.head_sha ?? null,
  };
}

/** True when the PR's head has moved past the commit its latest run reviewed. */
export function headMoved(input: Pick<VerdictInput, "runHeadSha" | "prHeadSha">): boolean {
  return Boolean(
    input.runHeadSha && input.prHeadSha && input.runHeadSha.toLowerCase() !== input.prHeadSha.toLowerCase()
  );
}

/** "P1 ×6, P2 ×1" for the non-zero severities, most severe first. */
export function severityBreakdown(counts: Record<ReviewSeverity, number>): string {
  return SEVERITIES.filter((s) => counts[s] > 0)
    .map((s) => `${s} ×${counts[s]}`)
    .join(", ");
}

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

export function verdictReason(input: VerdictInput): string {
  const parts: string[] = [];
  if (input.score != null) parts.push(`confidence ${input.score}/5`);
  if (input.openTotal > 0) {
    const breakdown = severityBreakdown(input.openCounts);
    parts.push(
      `${plural(input.openTotal, "open issue")}${breakdown ? ` (${breakdown})` : ""}`
    );
  } else if (input.reviewCount > 0) {
    parts.push("0 open issues");
  }
  if (input.reviewCount > 0) parts.push(`reviewed ${plural(input.reviewCount, "time")}`);
  if (input.runStatus === "degraded") parts.push("partial review");
  return parts.join(" · ");
}

export function deriveVerdict(input: VerdictInput): Verdict {
  const reason = verdictReason(input);
  if (input.jobActive || (input.runStatus != null && ACTIVE_RUN.has(input.runStatus))) {
    return { kind: "reviewing", label: "Reviewing", short: "Reviewing", reason };
  }
  // New commits since the latest review: whatever it found may already be fixed
  // or joined by new problems, so it decides nothing about the current head.
  if (headMoved(input)) {
    const moved = `head moved past the reviewed ${input.runHeadSha!.slice(0, 7)} to ${input.prHeadSha!.slice(0, 7)}`;
    return {
      kind: "stale",
      label: "Stale",
      short: "Stale review",
      reason: reason ? `${moved} · ${reason}` : moved,
    };
  }
  // A newer review that failed or was skipped still leaves earlier findings
  // standing; only call the PR unreviewed when nothing was ever finished.
  const finished = input.runStatus != null && FINISHED_RUN.has(input.runStatus);
  if (!finished && input.reviewCount === 0 && input.openTotal === 0) {
    const why = input.runStatusReason || input.runStatus || "no review yet";
    return { kind: "unreviewed", label: "Not reviewed", short: "Not reviewed", reason: why };
  }
  if (input.blockingCount > 0) {
    return { kind: "blocked", label: "Blocked", short: "Issues to fix", reason };
  }
  if (input.score != null && input.score < READY_MIN_SCORE) {
    return { kind: "blocked", label: "Blocked", short: "Low confidence", reason };
  }
  // Ready needs a score of at least READY_MIN_SCORE; a finished run without one cannot clear it.
  if (input.score == null && finished) {
    return { kind: "blocked", label: "Blocked", short: "No confidence score", reason };
  }
  // Ready needs a finished latest review: a failed, cancelled or skipped run
  // on the newest head says nothing about it, even if older reviews passed.
  if (!finished) {
    const why = input.runStatusReason || input.runStatus || "no review yet";
    const short = input.runStatus === "failed" ? "Review failed" : "Not reviewed";
    return { kind: "unreviewed", label: short, short, reason: reason ? `${why} · ${reason}` : why };
  }
  return { kind: "ready", label: "Ready to merge", short: "Ready to merge", reason };
}

/** Sort key for a severity string; unknown values sort last. */
export function severityRank(severity: string): number {
  const i = SEVERITIES.indexOf(severity as ReviewSeverity);
  return i === -1 ? SEVERITIES.length : i;
}
