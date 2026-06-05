"use client";

/**
 * ``/automations/{id}`` detail view (project 014, Phase 3 / NEURA-614).
 *
 * Layout:
 *
 *   - Header with name, scope badge, schedule, model and action
 *     buttons ("Run now", "Pause"/"Resume", "Edit").
 *   - Run history below — reverse chronological. Each run links to its
 *     chat via ``/chat?conversation={chat_id}`` so the user can read
 *     the brief in context.
 *
 * Permissions follow ``api_automations._require_edit``: actions are
 * shown if the user is admin OR the row owner.
 */

import { useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { ArrowLeft, ExternalLink, Pause, Pencil, Play, RefreshCw } from "lucide-react";

import { useSession } from "@/lib/auth/client";
import {
  patchAutomation,
  runNowAutomation,
  useAutomation,
  useAutomationRuns,
} from "@/lib/api/automations";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatModelLabel, formatRelative, formatCronShort } from "@/components/automations/utils";
import type { AutomationRun } from "@/types/automations";

function RunRow({ run }: { run: AutomationRun }) {
  const scheduledAt = new Date(run.scheduled_for);
  const finishedAt = run.finished_at ? new Date(run.finished_at) : null;
  const durationMs =
    finishedAt && run.started_at
      ? finishedAt.getTime() - new Date(run.started_at).getTime()
      : null;

  return (
    <div
      data-testid="run-row"
      data-run-id={run.id}
      className="flex flex-wrap items-center gap-3 rounded-md border bg-card p-3 text-sm"
    >
      <span
        aria-hidden
        data-testid="run-status-dot"
        data-run-status={run.status}
        className={
          "size-2 shrink-0 rounded-full " +
          (run.status === "succeeded"
            ? "bg-surface-success-foreground"
            : run.status === "failed"
              ? "bg-surface-error-foreground"
              : run.status === "running"
                ? "bg-surface-warning-foreground"
                : "bg-muted-foreground/60")
        }
      />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-2">
          <span className="font-medium text-foreground tabular-nums">
            {scheduledAt.toLocaleString()}
          </span>
          <Badge variant="secondary" className="text-[10px]">
            {run.status}
          </Badge>
          {run.model ? (
            <span className="text-xs text-muted-foreground">{run.model}</span>
          ) : null}
        </div>
        <div className="text-xs text-muted-foreground tabular-nums">
          {formatRelative(scheduledAt)}
          {durationMs !== null ? ` · ${Math.round(durationMs / 1000)}s` : ""}
          {run.cost_usd > 0 ? ` · $${run.cost_usd.toFixed(4)}` : ""}
          {run.tokens_in + run.tokens_out > 0
            ? ` · ${(run.tokens_in + run.tokens_out).toLocaleString()} tok`
            : ""}
        </div>
      </div>
      {run.chat_id ? (
        <Link
          href={`/chat?conversation=${run.chat_id}`}
          data-testid="run-chat-link"
          className="inline-flex items-center gap-1 text-xs text-primary hover:underline"
        >
          Open chat <ExternalLink className="size-3" aria-hidden />
        </Link>
      ) : (
        <span className="text-xs text-muted-foreground">no chat yet</span>
      )}
    </div>
  );
}

export default function AutomationDetailPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const automationId = params?.id;
  const { data: session } = useSession();
  const role = (session?.user as { role?: string; id?: string } | undefined)?.role;
  const userId = (session?.user as { id?: string } | undefined)?.id;
  const isAdmin = role === "admin";

  const { data: automation, error: automationError, mutate: mutateAutomation } =
    useAutomation(automationId);
  const { data: runs, mutate: mutateRuns, isLoading: runsLoading } =
    useAutomationRuns(automationId);

  const [busy, setBusy] = useState<"run" | "pause" | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const canEdit =
    automation !== undefined &&
    (isAdmin || (automation.owner_user_id === userId && automation.scope === "user") ||
      (automation.scope === "org" && (isAdmin || automation.owner_user_id === userId)));

  if (automationError) {
    return (
      <div className="rounded-lg border border-surface-error-border bg-surface-error p-4 text-sm text-surface-error-foreground">
        Failed to load automation. It may not exist or you may not have access.
      </div>
    );
  }

  if (!automation) {
    return (
      <div className="space-y-2" data-testid="automation-detail-loading">
        <div className="h-12 animate-pulse rounded-lg border bg-muted/40" />
        <div className="h-24 animate-pulse rounded-lg border bg-muted/40" />
        <div className="h-24 animate-pulse rounded-lg border bg-muted/40" />
      </div>
    );
  }

  const nextRunAt = new Date(automation.next_run_at);

  async function onRunNow() {
    if (!automation) return;
    setActionError(null);
    setBusy("run");
    try {
      await runNowAutomation(automation.id);
      await mutateRuns();
    } catch (err) {
      setActionError((err as Error).message || "Failed to enqueue run");
    } finally {
      setBusy(null);
    }
  }

  async function onTogglePause() {
    if (!automation) return;
    setActionError(null);
    setBusy("pause");
    try {
      const next = await patchAutomation(automation.id, { paused: !automation.paused });
      await mutateAutomation(next, { revalidate: false });
    } catch (err) {
      setActionError((err as Error).message || "Failed to toggle pause");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => router.push("/automations")}
          className="-ml-2"
        >
          <ArrowLeft className="mr-1 size-4" />
          All automations
        </Button>
      </div>

      <div className="space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <h1
                className="text-2xl font-bold tracking-tight"
                data-testid="automation-detail-name"
              >
                {automation.name}
              </h1>
              <Badge
                variant={automation.scope === "org" ? "default" : "secondary"}
                data-testid="automation-detail-scope"
              >
                {automation.scope === "org" ? "Org" : "Me"}
              </Badge>
              {automation.paused ? (
                <Badge variant="secondary" className="bg-surface-warning text-surface-warning-foreground">
                  Paused
                </Badge>
              ) : null}
            </div>
            <p className="mt-1 text-sm text-muted-foreground">
              {automation.description || (
                <span className="italic">No description</span>
              )}
            </p>
          </div>
          <div className="flex items-center gap-2">
            {canEdit ? (
              <>
                <Button
                  onClick={onRunNow}
                  disabled={busy !== null}
                  size="sm"
                  data-testid="run-now-button"
                >
                  <RefreshCw
                    className={
                      "mr-1 size-3.5 " + (busy === "run" ? "animate-spin" : "")
                    }
                    aria-hidden
                  />
                  Run now
                </Button>
                <Button
                  variant="outline"
                  onClick={onTogglePause}
                  disabled={busy !== null}
                  size="sm"
                  data-testid="pause-button"
                >
                  {automation.paused ? (
                    <>
                      <Play className="mr-1 size-3.5" aria-hidden />
                      Resume
                    </>
                  ) : (
                    <>
                      <Pause className="mr-1 size-3.5" aria-hidden />
                      Pause
                    </>
                  )}
                </Button>
                <Button variant="outline" size="sm" disabled data-testid="edit-button">
                  <Pencil className="mr-1 size-3.5" aria-hidden />
                  Edit
                </Button>
              </>
            ) : null}
          </div>
        </div>

        {actionError ? (
          <div
            className="rounded-md border border-surface-error-border bg-surface-error p-3 text-xs text-surface-error-foreground"
            data-testid="action-error"
          >
            {actionError}
          </div>
        ) : null}

        <div className="grid grid-cols-1 gap-3 rounded-lg border bg-card p-4 text-sm md:grid-cols-4">
          <div>
            <p className="text-xs text-muted-foreground">Kind</p>
            <p className="font-mono">
              {automation.kind} v{automation.kind_version}
            </p>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Schedule</p>
            <p className="font-mono text-xs">
              {formatCronShort(automation.schedule_cron, automation.schedule_tz)}
            </p>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Model</p>
            <p>{formatModelLabel(automation.model_config)}</p>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Next run</p>
            <p title={nextRunAt.toLocaleString()}>
              {automation.paused ? "paused" : formatRelative(nextRunAt)}
            </p>
          </div>
        </div>
      </div>

      <div className="space-y-3">
        <h2 className="text-lg font-semibold">Run history</h2>
        {runsLoading ? (
          <div className="space-y-2">
            {[1, 2, 3].map((i) => (
              <div key={i} className="h-14 animate-pulse rounded-lg border bg-muted/40" />
            ))}
          </div>
        ) : !runs || runs.length === 0 ? (
          <div
            className="rounded-md border border-dashed p-6 text-center text-sm text-muted-foreground"
            data-testid="no-runs"
          >
            No runs yet. The first run will appear here once the scheduler picks this up.
          </div>
        ) : (
          <div className="space-y-2" data-testid="run-history">
            {runs.map((run) => (
              <RunRow key={run.id} run={run} />
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
