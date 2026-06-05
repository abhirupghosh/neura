"use client";

import Link from "next/link";
import { ExternalLink, Clock } from "lucide-react";

import { useAutomation, useAutomationRun } from "@/lib/api/automations";

/**
 * Compact metadata row rendered at the top of any chat thread backed
 * by an ``automation_run_id``. Shows:
 *
 *   - automation kind + version (link to ``/automations/{id}`` — that
 *     page lands in Phase 3, but the link target is forward-compatible).
 *   - scheduled-for timestamp (relative + absolute on hover).
 *   - model used (deferred — surfaced via the run's chat messages in
 *     Phase 2 since the run row doesn't carry a model field yet).
 *   - cost (Phase 1 doesn't populate ``cost_usd`` for the canary, so
 *     we render an em-dash placeholder).
 *   - external "View Langfuse trace" link when ``langfuse_trace_id`` is
 *     present.
 *
 * The pill never blocks chat rendering: while the run lookup is in
 * flight we render a thin skeleton row, and errors collapse the pill
 * silently. The chat thread is the source of truth — this is just
 * orientation furniture.
 */
export function AutomationRunPill({ runId }: { runId: string }) {
  const { data: run, error: runError } = useAutomationRun(runId);
  const { data: automation } = useAutomation(run?.automation_id);

  if (runError) return null;
  if (!run) {
    return (
      <div
        aria-hidden
        className="mx-auto h-9 max-w-3xl animate-pulse rounded-md border bg-muted/40"
      />
    );
  }

  const scheduledFor = new Date(run.scheduled_for);
  const kindLabel = automation
    ? `${automation.kind} v${automation.kind_version}`
    : run.automation_id.slice(0, 8);
  const automationName = automation?.name ?? "Automation";

  return (
    <div
      data-testid="automation-run-pill"
      className="mx-auto flex max-w-3xl flex-wrap items-center gap-x-3 gap-y-1 rounded-md border bg-muted/30 px-3 py-2 text-xs text-muted-foreground"
    >
      <Link
        href={`/automations/${run.automation_id}`}
        className="font-medium text-foreground hover:underline"
      >
        {automationName}
      </Link>
      <span className="rounded-full bg-background px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
        {kindLabel}
      </span>

      <span className="flex items-center gap-1" title={scheduledFor.toLocaleString()}>
        <Clock className="size-3" aria-hidden />
        <time dateTime={scheduledFor.toISOString()}>
          {formatRelative(scheduledFor)}
        </time>
      </span>

      <span aria-label="Cost">
        cost:{" "}
        <span className="tabular-nums text-foreground">
          {run.cost_usd > 0 ? `$${run.cost_usd.toFixed(4)}` : "—"}
        </span>
      </span>

      <span aria-label="Status" className="ml-auto inline-flex items-center gap-1">
        <span
          className={
            "size-1.5 rounded-full " +
            (run.status === "succeeded"
              ? "bg-surface-success-foreground"
              : run.status === "failed"
                ? "bg-surface-error-foreground"
                : run.status === "running"
                  ? "bg-surface-warning-foreground"
                  : "bg-muted-foreground")
          }
          aria-hidden
        />
        {run.status}
      </span>

      {run.langfuse_trace_id && (
        <a
          href={`https://cloud.langfuse.com/trace/${run.langfuse_trace_id}`}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground hover:underline"
        >
          Langfuse <ExternalLink className="size-3" aria-hidden />
        </a>
      )}
    </div>
  );
}

function formatRelative(date: Date): string {
  const diffMs = Date.now() - date.getTime();
  const past = diffMs >= 0;
  const abs = Math.abs(diffMs);
  const minutes = Math.floor(abs / (1000 * 60));
  if (minutes < 1) return past ? "just now" : "in a moment";
  if (minutes < 60) return past ? `${minutes}m ago` : `in ${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return past ? `${hours}h ago` : `in ${hours}h`;
  const days = Math.floor(hours / 24);
  if (days < 7) return past ? `${days}d ago` : `in ${days}d`;
  return date.toLocaleDateString();
}
