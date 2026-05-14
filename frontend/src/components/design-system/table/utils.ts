import type { ComponentStatus } from "./types";

export function relativeTime(iso: string, now: Date = new Date()): string {
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "—";
  const diffMs = now.getTime() - t;
  const diffMin = Math.round(diffMs / 60_000);
  if (diffMin < 1) return "just now";
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffH = Math.round(diffMin / 60);
  if (diffH < 24) return `${diffH}h ago`;
  const diffD = Math.round(diffH / 24);
  if (diffD < 30) return `${diffD}d ago`;
  const diffMo = Math.round(diffD / 30);
  if (diffMo < 12) return `${diffMo}mo ago`;
  const diffY = Math.round(diffMo / 12);
  return `${diffY}y ago`;
}

export const STATUS_BADGE_CLASS: Record<ComponentStatus, string> = {
  draft: "bg-muted text-muted-foreground border-transparent",
  in_review: "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30",
  approved: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30",
  deprecated: "bg-rose-500/15 text-rose-700 dark:text-rose-300 border-rose-500/30",
};

export const CATEGORY_CHIP_CLASS: Record<string, string> = {
  action: "bg-sky-500/10 text-sky-700 dark:text-sky-300",
  input: "bg-indigo-500/10 text-indigo-700 dark:text-indigo-300",
  surface: "bg-slate-500/10 text-slate-700 dark:text-slate-300",
  navigation: "bg-violet-500/10 text-violet-700 dark:text-violet-300",
  feedback: "bg-amber-500/10 text-amber-700 dark:text-amber-300",
  "data-display": "bg-teal-500/10 text-teal-700 dark:text-teal-300",
  layout: "bg-gray-500/10 text-gray-700 dark:text-gray-300",
  overlay: "bg-fuchsia-500/10 text-fuchsia-700 dark:text-fuchsia-300",
};
