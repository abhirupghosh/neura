/**
 * Shared visual constants for the Sequences lens. Keeping these in one file
 * lets the index, detail, and tree-node components agree on how a status,
 * signal, or branch label should look without re-litigating the colours per
 * component.
 */

import type { BlockStatus, SequenceSignal } from "@/lib/design-system/types";

export const STATUS_BADGE_CLASSES: Record<BlockStatus, string> = {
  draft:
    "h-5 border-slate-400/40 bg-slate-500/10 px-1.5 text-[10px] uppercase tracking-wider text-slate-600 dark:text-slate-300",
  proposed:
    "h-5 border-amber-500/40 bg-amber-500/10 px-1.5 text-[10px] uppercase tracking-wider text-amber-700 dark:text-amber-300",
  approved:
    "h-5 border-emerald-500/40 bg-emerald-500/10 px-1.5 text-[10px] uppercase tracking-wider text-emerald-700 dark:text-emerald-300",
  rejected:
    "h-5 border-rose-500/40 bg-rose-500/10 px-1.5 text-[10px] uppercase tracking-wider text-rose-700 dark:text-rose-300",
  deprecated:
    "h-5 border-zinc-500/40 bg-zinc-500/10 px-1.5 text-[10px] uppercase tracking-wider text-zinc-600 dark:text-zinc-300",
};

export const SIGNAL_META: Record<
  SequenceSignal,
  { label: string; description: string; color: string; ringColor: string }
> = {
  signal_1: {
    label: "Signal 1",
    description: "Override — classification correction.",
    color:
      "border-violet-500/40 bg-violet-500/10 text-violet-700 dark:text-violet-300",
    ringColor: "ring-violet-500/40",
  },
  signal_2: {
    label: "Signal 2",
    description: "Edit — diff between AI draft and final reply.",
    color: "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300",
    ringColor: "ring-sky-500/40",
  },
  signal_3: {
    label: "Signal 3",
    description: "Outcome confirmation in batch review.",
    color:
      "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
    ringColor: "ring-emerald-500/40",
  },
};

/**
 * Branch labels used on connectors. Primary children (the `null`-labelled
 * happy path) are styled neutrally; alternates get a distinguishing colour
 * so the tree communicates "this is a fork in the road, not a step."
 */
export const BRANCH_LABEL_CLASSES: Record<string, string> = {
  edit: "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300",
  regenerate:
    "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  cancel: "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300",
  discard: "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300",
  retry: "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  error: "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300",
  high_conf:
    "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  med_conf: "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
  low_conf: "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300",
  alternative: "border-violet-500/40 bg-violet-500/10 text-violet-700 dark:text-violet-300",
};
