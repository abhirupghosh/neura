"use client";

import { Zap } from "lucide-react";

import { cn } from "@/lib/utils";
import type { SequenceSignal } from "@/lib/design-system/types";

import { SIGNAL_META } from "./constants";

interface SignalChipProps {
  signal: SequenceSignal;
  /** Compact mode drops the description and shrinks padding. */
  compact?: boolean;
  className?: string;
}

/**
 * Reusable pill that visualises a learning signal (`signal_1` / `signal_2`
 * / `signal_3`). Used on sequence cards, detail headers, and individual
 * step nodes — anywhere a step or sequence emits a signal worth surfacing.
 */
export function SignalChip({ signal, compact = false, className }: SignalChipProps) {
  const meta = SIGNAL_META[signal];
  if (!meta) return null;

  return (
    <span
      data-testid={`signal-chip-${signal}`}
      title={meta.description}
      className={cn(
        "inline-flex items-center gap-1 rounded-full border text-[10px] font-medium",
        compact ? "px-1.5 py-0.5" : "px-2 py-0.5 text-xs",
        meta.color,
        className,
      )}
    >
      <Zap className={compact ? "h-2.5 w-2.5" : "h-3 w-3"} aria-hidden />
      {meta.label}
    </span>
  );
}
