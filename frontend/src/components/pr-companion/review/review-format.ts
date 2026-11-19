/**
 * Pure helpers for the neura-review panel: labels, tones, ordering.
 * Kept out of the components so they are unit-testable without a DOM.
 */
import type { ReviewPanelFinding, ReviewPanelJob, ReviewPanelResponse } from "@/lib/api/reviews";

export type Tone = "error" | "warning" | "success" | "muted" | "info";

export const TONE_CLASS: Record<Tone, string> = {
  error: "bg-surface-error text-surface-error-foreground border-surface-error-border",
  warning: "bg-surface-warning text-surface-warning-foreground border-surface-warning-border",
  success: "bg-surface-success text-surface-success-foreground border-surface-success-border",
  info: "bg-primary/10 text-foreground border-primary/40",
  muted: "bg-muted text-muted-foreground border-border",
};

const STATUS_LABEL: Record<string, string> = {
  open: "Open",
  fixed: "Fixed",
  dismissed: "Dismissed",
  disputed: "Disputed",
  defended: "Defended",
  withdrawn: "Withdrawn",
  deferred: "Deferred",
  resolved_unchanged: "Resolved, unchanged",
  stale: "Stale",
  superseded: "Superseded",
};

const STATUS_SOURCE_LABEL: Record<string, string> = {
  review_run: "review",
  verifier_recheck: "verifier re-check",
  defend_withdraw: "defend/withdraw",
  maintainer_dismiss: "maintainer",
  outdated: "outdated",
  resolved: "thread resolved",
  reply: "reply",
  companion_ui: "Companion",
};

export function statusLabel(status: string): string {
  return STATUS_LABEL[status] ?? status;
}

export function statusSourceLabel(source: string | null): string | null {
  if (!source) return null;
  return STATUS_SOURCE_LABEL[source] ?? source;
}

export function statusTone(status: string): Tone {
  if (status === "open") return "error";
  if (status === "disputed" || status === "deferred") return "warning";
  if (status === "fixed" || status === "withdrawn" || status === "resolved_unchanged") {
    return "success";
  }
  return "muted";
}

export function severityTone(severity: string): Tone {
  if (severity === "P0" || severity === "P1") return "error";
  if (severity === "P2") return "warning";
  return "muted";
}

export function jobTone(status: string): Tone {
  if (status === "succeeded") return "success";
  if (status === "failed") return "error";
  if (status === "pending" || status === "claimed" || status === "running") return "info";
  return "muted";
}

/** Job statuses that mean work is still in flight. */
export const ACTIVE_JOB_STATUSES: ReadonlySet<string> = new Set(["pending", "claimed", "running"]);

/** Finding statuses that still need attention (the backend's `UNRESOLVED_FINDING_STATUSES`). */
const UNRESOLVED_STATUSES: ReadonlySet<string> = new Set(["open", "disputed"]);

export function isUnresolvedStatus(status: string): boolean {
  return UNRESOLVED_STATUSES.has(status);
}

export function hasActiveWork(
  jobs: ReviewPanelJob[],
  runStatus: string | null | undefined
): boolean {
  return jobs.some((j) => ACTIVE_JOB_STATUSES.has(j.status)) || runStatus === "queued" || runStatus === "running";
}

export const LIVE_REFRESH_MS = 15_000;
/** While the panel schedules a PR metadata backfill, poll this often, this many times. */
export const BACKFILL_REFRESH_MS = 5_000;
export const MAX_BACKFILL_POLLS = 6;

/**
 * SWR refresh interval for the review panel: live while work runs, briefly
 * while a reviewed PR's metadata is being backfilled (the server returns
 * `pr: null` and fetches it in the background), else off. `backfillPolls`
 * counts those short polls so an unfetchable PR stops after a few.
 */
export function panelRefreshMs(
  latest: ReviewPanelResponse | undefined,
  backfillPolls: { current: number }
): number {
  if (!latest) return 0;
  if (hasActiveWork(latest.jobs, latest.run?.status)) return LIVE_REFRESH_MS;
  const backfilling = latest.pr == null && (latest.run != null || latest.findings.length > 0);
  if (!backfilling) {
    backfillPolls.current = 0;
    return 0;
  }
  if (backfillPolls.current >= MAX_BACKFILL_POLLS) return 0;
  backfillPolls.current += 1;
  return BACKFILL_REFRESH_MS;
}

export function countOpen(findings: ReviewPanelFinding[]): number {
  return findings.filter((f) => isUnresolvedStatus(f.status)).length;
}

/** Chip classes for a finding severity (P0/P1 danger, P2 warning, else muted). */
export function severityChipClass(severity: string): string {
  return TONE_CLASS[severityTone(severity)];
}

export function shortSha(sha: string | null | undefined): string {
  return sha ? sha.slice(0, 7) : "";
}

export function lineRange(start: number, end: number | null): string {
  return end && end !== start ? `L${start}-L${end}` : `L${start}`;
}

const EVENT_LABEL: Record<string, string> = {
  created: "Found",
  reseen: "Seen again",
  moved: "Moved",
  reopened: "Reopened",
  posted: "Posted to GitHub",
  fixed: "Fixed",
  dismissed: "Dismissed",
  disputed: "Disputed",
  defended: "Defended",
  withdrawn: "Withdrawn",
  deferred: "Deferred",
  resolved_unchanged: "Resolved, unchanged",
  stale: "Stale",
  superseded: "Superseded",
  sibling_recheck: "Sibling re-check",
  explanation: "Explained",
};

export function eventLabel(event: string): string {
  return EVENT_LABEL[event] ?? event.replace(/_/g, " ");
}

export function formatUsage(usage: Record<string, unknown> | null): string | null {
  if (!usage) return null;
  const parts: string[] = [];
  const num = (k: string) => (typeof usage[k] === "number" ? (usage[k] as number) : null);
  const tin = num("tokens_in");
  const tout = num("tokens_out");
  const turns = num("turns");
  const cost = num("cost_usd");
  if (tin !== null || tout !== null) {
    parts.push(`${(tin ?? 0).toLocaleString("en-US")} in / ${(tout ?? 0).toLocaleString("en-US")} out tokens`);
  }
  if (turns !== null) parts.push(`${turns} turns`);
  if (cost !== null) parts.push(`$${cost.toFixed(2)}`);
  return parts.length ? parts.join(", ") : null;
}
