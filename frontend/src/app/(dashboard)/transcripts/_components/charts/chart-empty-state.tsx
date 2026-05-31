/**
 * Shared empty / loading / error state for the analytics charts.
 *
 * Avoids "card jumps from spinner to chart" jitter by reserving the
 * same vertical space all three states use. Pads on all sides with
 * concentric radius matching the parent card.
 */

import { AlertCircle, Loader2, LineChart } from "lucide-react";

import { cn } from "@/lib/utils";

export interface ChartEmptyStateProps {
  variant: "loading" | "empty" | "error" | "no-data";
  message?: string;
  className?: string;
}

const COPY = {
  loading: "Loading…",
  empty: "No data in this window yet.",
  error: "Couldn't load this chart.",
  "no-data": "No data matches the current filters.",
} as const;

export function ChartEmptyState({ variant, message, className }: ChartEmptyStateProps) {
  const Icon =
    variant === "loading"
      ? Loader2
      : variant === "error"
        ? AlertCircle
        : LineChart;
  const text = message ?? COPY[variant];
  const isError = variant === "error";

  return (
    <div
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
      role="status"
      aria-live="polite"
    >
      <Icon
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
    </div>
  );
}
