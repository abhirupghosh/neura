"use client";

/**
 * One row in the ``/automations`` list view.
 *
 * Phase 3 design language: dense card with the kind/scope at top-left,
 * a status sparkline of the last 7 days down the middle, and the
 * relative "last/next run" timestamps anchored to the right. Avoids
 * the heavyweight CRUD-table look — each row is a clickable target
 * that deep-links to the detail page.
 *
 * The sparkline takes an ``AutomationRun[]`` directly so the parent
 * page can decide how to fetch (per-row SWR vs. a single batched
 * endpoint). When ``runs`` is missing we still render the row, just
 * without the trailing trend dots.
 */

import Link from "next/link";
import { Pause, Play, Sparkles } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { Automation, AutomationRun } from "@/types/automations";

import { formatRelative, formatModelLabel, formatCronShort } from "./utils";

export interface AutomationCardProps {
  automation: Automation;
  recentRuns?: AutomationRun[];
  className?: string;
}

const DOT_COUNT = 7;

/**
 * Render up to ``DOT_COUNT`` status dots, oldest-on-the-left. Missing
 * runs are rendered as a thin neutral dot so the row keeps its rhythm
 * even on a brand-new automation that has only run once or twice.
 */
function StatusSparkline({ runs }: { runs: AutomationRun[] | undefined }) {
  // ``recentRuns`` from the API is newest-first; we want oldest-first
  // visually so the trend reads left-to-right.
  const sliced = (runs ?? []).slice(0, DOT_COUNT).reverse();
  const filler = Math.max(0, DOT_COUNT - sliced.length);

  return (
    <div
      className="flex items-center gap-1"
      aria-label={`Last ${sliced.length} runs`}
      data-testid="automation-sparkline"
    >
      {Array.from({ length: filler }).map((_, i) => (
        <span
          key={`empty-${i}`}
          className="size-1.5 rounded-full bg-muted"
          aria-hidden
        />
      ))}
      {sliced.map((run) => (
        <span
          key={run.id}
          title={`${run.status} · ${new Date(run.scheduled_for).toLocaleString()}`}
          className={cn(
            "size-1.5 rounded-full",
            run.status === "succeeded"
              ? "bg-surface-success-foreground"
              : run.status === "failed"
                ? "bg-surface-error-foreground"
                : run.status === "running"
                  ? "bg-surface-warning-foreground"
                  : run.status === "succeeded_with_truncation" ||
                      run.status === "succeeded_with_fallback"
                    ? "bg-surface-warning-foreground"
                    : "bg-muted-foreground/60",
          )}
          aria-hidden
        />
      ))}
    </div>
  );
}

function sumCostThisMonth(runs: AutomationRun[] | undefined): number {
  if (!runs || runs.length === 0) return 0;
  const monthStart = new Date();
  monthStart.setUTCDate(1);
  monthStart.setUTCHours(0, 0, 0, 0);
  return runs.reduce((total, run) => {
    const scheduledAt = new Date(run.scheduled_for);
    if (scheduledAt >= monthStart) {
      return total + (run.cost_usd ?? 0);
    }
    return total;
  }, 0);
}

export function AutomationCard({ automation, recentRuns, className }: AutomationCardProps) {
  const lastRun = recentRuns?.[0];
  const lastRunStatus = lastRun?.status ?? "—";
  const lastRunRelative = lastRun ? formatRelative(new Date(lastRun.scheduled_for)) : "never";
  const nextRunRelative = automation.paused
    ? "paused"
    : formatRelative(new Date(automation.next_run_at));
  const modelLabel = formatModelLabel(automation.model_config);
  const costThisMonth = sumCostThisMonth(recentRuns);
  const ScopeIcon = automation.paused ? Pause : Play;

  return (
    <Link
      href={`/automations/${automation.id}`}
      data-testid="automation-card"
      data-automation-id={automation.id}
      className={cn(
        "group block rounded-lg border bg-card p-4 transition-colors hover:border-primary/40 hover:bg-accent/30",
        automation.paused && "opacity-70",
        className,
      )}
    >
      <div className="flex flex-wrap items-start gap-4">
        {/* Left: name + kind + scope */}
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <ScopeIcon
              className={cn(
                "size-3.5",
                automation.paused ? "text-muted-foreground" : "text-surface-success-foreground",
              )}
              aria-hidden
            />
            <h3
              className="truncate text-sm font-medium text-foreground"
              data-testid="automation-card-name"
            >
              {automation.name}
            </h3>
            <Badge
              variant={automation.scope === "org" ? "default" : "secondary"}
              className="text-[10px]"
              data-testid="automation-card-scope"
            >
              {automation.scope === "org" ? "Org" : "Me"}
            </Badge>
          </div>
          <p className="mt-1 truncate text-xs text-muted-foreground">
            <span className="font-mono">
              {automation.kind} v{automation.kind_version}
            </span>
            {automation.description ? <> · {automation.description}</> : null}
          </p>
        </div>

        {/* Middle: sparkline + model */}
        <div className="flex flex-col items-start gap-1">
          <StatusSparkline runs={recentRuns} />
          <span
            className="inline-flex items-center gap-1 text-[10px] text-muted-foreground"
            data-testid="automation-card-model"
          >
            <Sparkles className="size-3" aria-hidden />
            {modelLabel}
          </span>
        </div>

        {/* Right: last/next + cost */}
        <div className="text-right text-xs text-muted-foreground tabular-nums">
          <div data-testid="automation-card-last-run">
            <span
              className={cn(
                "mr-1 inline-block size-1.5 rounded-full",
                lastRunStatus === "succeeded"
                  ? "bg-surface-success-foreground"
                  : lastRunStatus === "failed"
                    ? "bg-surface-error-foreground"
                    : lastRunStatus === "running"
                      ? "bg-surface-warning-foreground"
                      : "bg-muted-foreground/60",
              )}
              aria-hidden
            />
            last {lastRunRelative}
          </div>
          <div data-testid="automation-card-next-run">next {nextRunRelative}</div>
          <div
            className="text-foreground"
            data-testid="automation-card-cost"
            title={`Sum of cost_usd for runs scheduled this month — schedule: ${formatCronShort(automation.schedule_cron, automation.schedule_tz)}`}
          >
            ${costThisMonth.toFixed(2)} <span className="text-muted-foreground">this mo.</span>
          </div>
        </div>
      </div>
    </Link>
  );
}
