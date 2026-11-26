/**
 * Shared empty / loading / error state for the analytics charts.
 *
 * Avoids "card jumps from spinner to chart" jitter by reserving the
 * same vertical space all three states use. Pads on all sides with
 * concentric radius matching the parent card.
 *
 * Empty and no-data variants delegate to the shared <EmptyState>
 * primitive so the language and visual treatment stay consistent with
 * the rest of the app. Loading and error are kept as lightweight
 * in-place indicators — they're transient and don't need the full
 * editorial treatment.
 */

import { AlertCircle, BarChart2, Loader2 } from "lucide-react";

import { EmptyState } from "@/components/ui/empty-state";
import { cn } from "@/lib/utils";

export interface ChartEmptyStateProps {
  variant: "loading" | "empty" | "error" | "no-data";
  message?: string;
  className?: string;
}

const EMPTY_COPY = {
  empty: "No sessions in this window",
  "no-data": "No data matches the current filters.",
} as const;

export function ChartEmptyState({ variant, message, className }: ChartEmptyStateProps) {
  // Empty / no-data → full EmptyState primitive (editorial, branded).
  if (variant === "empty" || variant === "no-data") {
    const defaultMsg = EMPTY_COPY[variant];
    return (
      <EmptyState
        icon={BarChart2}
        title={message ?? defaultMsg}
        variant="bare"
        className={cn("h-64", className)}
      />
    );
  }

  // Loading / error → lightweight inline indicator (transient states
  // don't need the full editorial treatment).
  const StatusIcon = variant === "loading" ? Loader2 : AlertCircle;
  const text =
    message ??
    (variant === "loading" ? "Loading…" : "Couldn't load this chart.");
  const isError = variant === "error";

  return (
    <output
      className={cn(
        // Concentric radius (Card uses `rounded-2xl` w/ p-6 inside;
        // the empty state sits flush so it carries the same radius).
        "flex h-64 flex-col items-center justify-center gap-3 rounded-xl",
        // Subtle layered shadow over a border keeps the card distinct
        // without a hard line — matches the project's surface
        // treatment.
        "bg-muted/30 text-muted-foreground",
        // text-wrap: pretty avoids orphan words on the message line.
        "[text-wrap:pretty]",
        isError && "text-destructive",
        className,
      )}
      aria-live="polite"
    >
      <StatusIcon
        aria-hidden
        className={cn(
          "size-6",
          variant === "loading" && "animate-spin",
          // Subtle, not pulsing — uses opacity over scale so it
          // composites on the GPU without will-change.
          variant !== "loading" && "opacity-60",
        )}
      />
      <p className="text-sm">{text}</p>
    </output>
  );
}
