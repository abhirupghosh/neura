/**
 * Status -> semantic tone mapping for StatusBadge (and any other status UI).
 * Kept out of status-badge.tsx so that component file only exports components
 * (React Fast Refresh / react-doctor only-export-components). See DESIGN.md.
 */
export type StatusTone =
  | "success"
  | "warning"
  | "error"
  | "info"
  | "neutral"
  | "accent";

// Common domain statuses -> tone. Extend as needed; keep one tone per concept.
const STATUS_TONE: Record<string, StatusTone> = {
  approved: "success",
  active: "success",
  online: "success",
  passing: "success",
  passed: "success",
  done: "success",
  merged: "success",
  ready: "success",
  proposed: "info",
  pending: "warning",
  queued: "warning",
  running: "info",
  syncing: "info",
  draft: "warning",
  review: "info",
  "in review": "info",
  "changes requested": "error",
  blocked: "error",
  failed: "error",
  error: "error",
  rejected: "error",
  overdue: "error",
  offline: "neutral",
  deprecated: "neutral",
  archived: "neutral",
  closed: "neutral",
};

export function statusTone(status: string): StatusTone {
  return STATUS_TONE[status.trim().toLowerCase()] ?? "neutral";
}

// Title-case a status string so casing is uniform regardless of source.
export function titleCaseStatus(s: string): string {
  return s
    .trim()
    .toLowerCase()
    .replace(
      /(^|\s|-|_)(\w)/g,
      (_, sep: string, ch: string) =>
        sep.replace(/[-_]/, " ") + ch.toUpperCase(),
    );
}
