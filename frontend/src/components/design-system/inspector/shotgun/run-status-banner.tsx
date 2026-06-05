/**
 * Top-of-grid banner reflecting the active run's lifecycle state. Polled
 * status comes in from ``useShotgunRun``; we just render the headline.
 */
"use client";

import { CheckCircle2, Loader2, AlertCircle, Clock } from "lucide-react";

import { cn } from "@/lib/utils";
import type { PrototypeRunWithVariants } from "@/lib/design-system/types";

interface RunStatusBannerProps {
  run: PrototypeRunWithVariants;
}

function durationSeconds(run: PrototypeRunWithVariants): number | null {
  if (!run.started_at || !run.completed_at) return null;
  const a = Date.parse(run.started_at);
  const b = Date.parse(run.completed_at);
  if (Number.isNaN(a) || Number.isNaN(b)) return null;
  return Math.max(0, Math.round((b - a) / 1000));
}

export function RunStatusBanner({ run }: RunStatusBannerProps) {
  let icon = <Clock className="size-3.5" />;
  let tone = "border-muted bg-muted/40 text-muted-foreground";
  let label = `Queued — ${run.count} variants requested`;

  if (run.status === "running") {
    icon = <Loader2 className="size-3.5 animate-spin" />;
    tone = "border-surface-warning-border bg-surface-warning text-surface-warning-foreground";
    label = `Generating ${run.count} variants…`;
  } else if (run.status === "completed") {
    const secs = durationSeconds(run);
    icon = <CheckCircle2 className="size-3.5" />;
    tone = "border-surface-success-border bg-surface-success text-surface-success-foreground";
    label = secs != null
      ? `Generated ${run.variants.length} variants in ${secs}s`
      : `Generated ${run.variants.length} variants`;
  } else if (run.status === "failed") {
    icon = <AlertCircle className="size-3.5" />;
    tone = "border-destructive/40 bg-destructive/5 text-destructive";
    label = run.error
      ? `Run failed: ${run.error}`
      : "Run failed";
  } else if (run.status === "cancelled") {
    icon = <AlertCircle className="size-3.5" />;
    tone = "border-muted bg-muted/40 text-muted-foreground";
    label = "Run cancelled";
  }

  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-xs",
        tone,
      )}
      data-testid="shotgun-run-status"
      data-status={run.status}
    >
      {icon}
      <span>{label}</span>
      {run.focus_prompt ? (
        <span className="ml-auto truncate font-mono text-[10px] opacity-80">
          focus: {run.focus_prompt}
        </span>
      ) : null}
    </div>
  );
}
