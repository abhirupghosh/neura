/**
 * Shared visual constants for the Sequences lens. Keeping these in one file
 * lets the index, detail, and tree-node components agree on how a status,
 * signal, or branch label should look without re-litigating the colours per
 * component.
 */

import type { BlockStatus, SequenceSignal } from "@/lib/design-system/types";

export const STATUS_BADGE_CLASSES: Record<BlockStatus, string> = {
  draft:
    "h-5 border-border bg-muted px-1.5 text-[10px] uppercase tracking-wider text-muted-foreground",
  proposed:
    "h-5 border-surface-warning-border bg-surface-warning px-1.5 text-[10px] uppercase tracking-wider text-surface-warning-foreground",
  approved:
    "h-5 border-surface-success-border bg-surface-success px-1.5 text-[10px] uppercase tracking-wider text-surface-success-foreground",
  rejected:
    "h-5 border-surface-error-border bg-surface-error px-1.5 text-[10px] uppercase tracking-wider text-surface-error-foreground",
  deprecated:
    "h-5 border-border bg-muted px-1.5 text-[10px] uppercase tracking-wider text-muted-foreground",
};

export const SIGNAL_META: Record<
  SequenceSignal,
  { label: string; description: string; color: string; ringColor: string }
> = {
  signal_1: {
    label: "Signal 1",
    description: "Override — classification correction.",
    color:
      "border-border bg-accent text-accent-foreground",
    ringColor: "ring-ring/40",
  },
  signal_2: {
    label: "Signal 2",
    description: "Edit — diff between AI draft and final reply.",
    color: "border-surface-info-border bg-surface-info text-surface-info-foreground",
    ringColor: "ring-surface-info-border",
  },
  signal_3: {
    label: "Signal 3",
    description: "Outcome confirmation in batch review.",
    color:
      "border-surface-success-border bg-surface-success text-surface-success-foreground",
    ringColor: "ring-surface-success-border",
  },
};

/**
 * Branch labels used on connectors. Primary children (the `null`-labelled
 * happy path) are styled neutrally; alternates get a distinguishing colour
 * so the tree communicates "this is a fork in the road, not a step."
 */
export const BRANCH_LABEL_CLASSES: Record<string, string> = {
  edit: "border-surface-info-border bg-surface-info text-surface-info-foreground",
  regenerate:
    "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
  cancel: "border-surface-error-border bg-surface-error text-surface-error-foreground",
  discard: "border-surface-error-border bg-surface-error text-surface-error-foreground",
  retry: "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
  error: "border-surface-error-border bg-surface-error text-surface-error-foreground",
  high_conf:
    "border-surface-success-border bg-surface-success text-surface-success-foreground",
  med_conf: "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
  low_conf: "border-surface-error-border bg-surface-error text-surface-error-foreground",
  alternative: "border-border bg-accent text-accent-foreground",
};
