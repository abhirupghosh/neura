/**
 * Header status pill for the CI checks panel (NEURA-500 phase 8).
 *
 * Renders a coloured pill — green ("Passing"), red ("Failing"), amber
 * ("Pending"), gray ("Neutral" / "No checks"). Standalone so other
 * surfaces (readiness card, stack rows) can reuse the same vocabulary
 * later without re-deriving the colour map.
 */

import {
  CheckCircle2,
  Circle,
  CircleSlash,
  Loader2,
  XCircle,
} from "lucide-react";

import { cn } from "@/lib/utils";
import type { ChecksOverallStatus } from "@/lib/pr-checks";

export interface PrChecksSummaryPillProps {
  status: ChecksOverallStatus;
  /** Optional override for the label (e.g. include count). */
  label?: string;
  className?: string;
}

interface PillVariant {
  Icon: React.ComponentType<{ className?: string; size?: number }>;
  defaultLabel: string;
  bgClass: string;
  textClass: string;
  iconClass: string;
  spin?: boolean;
}

const VARIANTS: Record<ChecksOverallStatus, PillVariant> = {
  passing: {
    Icon: CheckCircle2,
    defaultLabel: "Passing",
    bgClass: "bg-surface-success",
    textClass: "text-surface-success-foreground",
    iconClass: "text-surface-success-foreground",
  },
  failing: {
    Icon: XCircle,
    defaultLabel: "Failing",
    bgClass: "bg-surface-error",
    textClass: "text-surface-error-foreground",
    iconClass: "text-surface-error-foreground",
  },
  pending: {
    Icon: Loader2,
    defaultLabel: "Pending",
    bgClass: "bg-surface-warning",
    textClass: "text-surface-warning-foreground",
    iconClass: "text-surface-warning-foreground",
    spin: true,
  },
  neutral: {
    Icon: CircleSlash,
    defaultLabel: "Neutral",
    bgClass: "bg-muted",
    textClass: "text-muted-foreground",
    iconClass: "text-muted-foreground",
  },
  no_checks: {
    Icon: Circle,
    defaultLabel: "No checks",
    bgClass: "bg-muted",
    textClass: "text-muted-foreground",
    iconClass: "text-muted-foreground",
  },
};

export function PrChecksSummaryPill({
  status,
  label,
  className,
}: PrChecksSummaryPillProps) {
  const variant = VARIANTS[status];
  const { Icon: StatusGlyph } = variant;
  return (
    <output
      data-status={status}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium",
        variant.bgClass,
        variant.textClass,
        className
      )}
    >
      <StatusGlyph
        size={14}
        className={cn(variant.iconClass, variant.spin && "animate-spin")}
      />
      <span>{label ?? variant.defaultLabel}</span>
    </output>
  );
}
