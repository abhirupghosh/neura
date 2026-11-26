/**
 * Status iconography for a single check-run (NEURA-500 phase 8).
 *
 * Maps the ``(status, conclusion)`` 2-tuple to a Lucide icon plus colour
 * class. Centralized so every renderer (row, group header, top-level
 * pill) tells the same visual story.
 */

import {
  AlertTriangle,
  CheckCircle2,
  CircleHelp,
  CircleSlash,
  Clock,
  Loader2,
  Minus,
  XCircle,
} from "lucide-react";

import { cn } from "@/lib/utils";
import type { CheckConclusion, CheckStatus } from "@/lib/api/pr-diff";

export interface PrCheckStatusIconProps {
  status: CheckStatus;
  conclusion: CheckConclusion;
  /** Pixel size for the icon. Defaults to 16 (h-4 w-4 equivalent). */
  size?: number;
  className?: string;
}

interface IconVariant {
  Icon: React.ComponentType<{ className?: string; size?: number }>;
  colorClass: string;
  ariaLabel: string;
  /** Suffix appended to `data-state` for fine-grained test targeting. */
  state: string;
  /** Set true for spinners so we apply `animate-spin` once at the wrapper. */
  spin?: boolean;
}

/**
 * Resolve a (status, conclusion) pair to a presentation variant.
 *
 * In-progress and queued checks ignore ``conclusion`` (it's always null
 * while live). For completed checks, ``conclusion`` is authoritative —
 * we fall back to a generic "?" pill if GitHub ever ships a verdict we
 * don't recognize (forward-compat: don't crash on unknown enum values).
 */
export function resolveCheckIconVariant(
  status: CheckStatus,
  conclusion: CheckConclusion
): IconVariant {
  if (status === "in_progress") {
    return {
      Icon: Loader2,
      colorClass: "text-surface-warning-foreground",
      ariaLabel: "In progress",
      state: "in_progress",
      spin: true,
    };
  }
  if (status === "queued") {
    return {
      Icon: Clock,
      colorClass: "text-muted-foreground",
      ariaLabel: "Queued",
      state: "queued",
    };
  }
  // completed — verdict drives the icon
  switch (conclusion) {
    case "success":
      return {
        Icon: CheckCircle2,
        colorClass: "text-surface-success-foreground",
        ariaLabel: "Success",
        state: "success",
      };
    case "failure":
    case "timed_out":
      return {
        Icon: XCircle,
        colorClass: "text-surface-error-foreground",
        ariaLabel: conclusion === "failure" ? "Failure" : "Timed out",
        state: conclusion,
      };
    case "action_required":
      return {
        Icon: AlertTriangle,
        colorClass: "text-surface-warning-foreground",
        ariaLabel: "Action required",
        state: "action_required",
      };
    case "cancelled":
    case "stale":
      return {
        Icon: CircleSlash,
        colorClass: "text-muted-foreground",
        ariaLabel: conclusion === "cancelled" ? "Cancelled" : "Stale",
        state: conclusion,
      };
    case "neutral":
    case "skipped":
      return {
        Icon: Minus,
        colorClass: "text-muted-foreground",
        ariaLabel: conclusion === "neutral" ? "Neutral" : "Skipped",
        state: conclusion,
      };
    case null:
      return {
        Icon: CircleHelp,
        colorClass: "text-muted-foreground",
        ariaLabel: "Unknown",
        state: "unknown",
      };
    default:
      return {
        Icon: CircleHelp,
        colorClass: "text-muted-foreground",
        ariaLabel: "Unknown",
        state: "unknown",
      };
  }
}

export function PrCheckStatusIcon({
  status,
  conclusion,
  size = 16,
  className,
}: PrCheckStatusIconProps) {
  const variant = resolveCheckIconVariant(status, conclusion);
  const { Icon: StatusGlyph } = variant;
  return (
    <span
      data-state={variant.state}
      className={cn("inline-flex items-center justify-center", className)}
    >
      <StatusGlyph
        aria-hidden
        size={size}
        className={cn(variant.colorClass, variant.spin && "animate-spin")}
      />
      <span className="sr-only">{variant.ariaLabel}</span>
    </span>
  );
}
