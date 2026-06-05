import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "@/lib/utils";

/**
 * One badge, one casing, one color per status — the single source for every
 * status/state pill in the app. Built on the semantic `surface-*` tokens
 * (see frontend/DESIGN.md). Replaces the ad-hoc amber/emerald/rose pills the
 * audit found drifting in casing and color across surfaces (e.g. Catalog's
 * uppercase amber DRAFT vs Screens' lowercase grey draft).
 */
const statusBadgeVariants = cva(
  "inline-flex w-fit shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-medium [&>svg]:size-3 [&>svg]:pointer-events-none",
  {
    variants: {
      tone: {
        success:
          "bg-surface-success text-surface-success-foreground border-surface-success-border",
        warning:
          "bg-surface-warning text-surface-warning-foreground border-surface-warning-border",
        error:
          "bg-surface-error text-surface-error-foreground border-surface-error-border",
        info: "bg-surface-info text-surface-info-foreground border-surface-info-border",
        neutral: "bg-muted text-muted-foreground border-transparent",
        accent:
          "bg-brand-accent/15 text-brand-accent border-transparent",
      },
    },
    defaultVariants: { tone: "neutral" },
  },
);

export type StatusTone = NonNullable<
  VariantProps<typeof statusBadgeVariants>["tone"]
>;

// Common domain statuses -> tone. Extend as needed; keep one tone per concept.
const STATUS_TONE: Record<string, StatusTone> = {
  // lifecycle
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

// Title-case the label so casing is uniform regardless of the source string.
function titleCase(s: string): string {
  return s
    .trim()
    .toLowerCase()
    .replace(/(^|\s|-|_)(\w)/g, (_, sep: string, ch: string) => sep.replace(/[-_]/, " ") + ch.toUpperCase());
}

export interface StatusBadgeProps
  extends Omit<React.ComponentProps<"span">, "children"> {
  /** Domain status string; resolves tone + label automatically. */
  status?: string;
  /** Override the resolved tone. */
  tone?: StatusTone;
  /** Show a leading dot. */
  dot?: boolean;
  /** Custom label/content; defaults to a title-cased `status`. */
  children?: React.ReactNode;
}

export function StatusBadge({
  status,
  tone,
  dot = false,
  className,
  children,
  ...props
}: StatusBadgeProps) {
  const resolvedTone = tone ?? (status ? statusTone(status) : "neutral");
  const label = children ?? (status ? titleCase(status) : null);

  return (
    <span
      data-slot="status-badge"
      className={cn(statusBadgeVariants({ tone: resolvedTone }), className)}
      {...props}
    >
      {dot && (
        <span className="size-1.5 shrink-0 rounded-full bg-current" aria-hidden />
      )}
      {label}
    </span>
  );
}
