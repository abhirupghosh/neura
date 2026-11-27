import * as React from "react";
import { cva } from "class-variance-authority";

import { cn } from "@/lib/utils";
import {
  statusTone,
  titleCaseStatus,
  type StatusTone,
} from "@/components/ui/status-tone";

/**
 * One badge, one casing, one color per status — the single source for every
 * status/state pill in the app. Built on the semantic `surface-*` tokens
 * (see frontend/DESIGN.md). Replaces the ad-hoc amber/emerald/rose pills the
 * audit found drifting in casing and color across surfaces (e.g. Catalog's
 * uppercase amber DRAFT vs Screens' lowercase grey draft). Tone resolution and
 * the status map live in `status-tone.ts`.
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
        accent: "bg-brand-accent/15 text-brand-accent border-transparent",
      },
    },
    defaultVariants: { tone: "neutral" },
  },
);

export interface StatusBadgeProps
  extends Omit<React.ComponentProps<"span">, "children"> {
  /** Domain status string; resolves tone + label automatically. */
  status?: string;
  /** Override the resolved tone. */
  tone?: StatusTone;
  /** Show a leading dot. */
  dot?: boolean;
  /** Keep the tone fill, and draw an edge that clears 3:1. */
  contrast?: boolean;
  /** Custom label/content; defaults to a title-cased `status`. */
  children?: React.ReactNode;
}

export function StatusBadge({
  status,
  tone,
  dot = false,
  contrast = false,
  className,
  children,
  ...props
}: StatusBadgeProps) {
  const resolvedTone = tone ?? (status ? statusTone(status) : "neutral");
  const label = children ?? (status ? titleCaseStatus(status) : null);

  return (
    <span
      data-slot="status-badge"
      className={cn(
        statusBadgeVariants({ tone: resolvedTone }),
        contrast && "min-h-6 border-foreground/70",
        className,
      )}
      {...props}
    >
      {dot && (
        <span className="size-1.5 shrink-0 rounded-full bg-current" aria-hidden />
      )}
      {label}
    </span>
  );
}
