"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import useSWR from "swr";
import {
  Activity,
  FlaskConical,
  GitBranch,
  HeartPulse,
  Rocket,
  ShieldCheck,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { getProject } from "@/lib/api";
import { listIssues, listPRs } from "@/lib/api/github";
import type { Project } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

type StageStatus = "healthy" | "warning" | "error" | "idle" | "running";

interface Stage {
  id: string;
  label: string;
  description: string;
  icon: typeof GitBranch;
  status: StageStatus;
  metric: string;
  detail: string;
}

const STATUS_STYLES: Record<StageStatus, string> = {
  healthy:
    "border-tone-success-text/30 bg-tone-success-bg text-tone-success-text",
  warning:
    "border-tone-warning-text/30 bg-tone-warning-bg text-tone-warning-text",
  error: "border-tone-danger-text/30 bg-tone-danger-bg text-tone-danger-text",
  idle: "border-border-default bg-bg-muted text-text-secondary",
  running: "border-tone-info-text/40 bg-tone-info-bg text-tone-info-text",
};

const STATUS_LABEL: Record<StageStatus, string> = {
  healthy: "Succeeded",
  warning: "Attention",
  error: "Failed",
  idle: "Idle",
  running: "In progress",
};

export default function PipelinePage() {
  const params = useParams();
  const projectId = params.projectId as string;
  const base = `/projects/${projectId}`;
  const [selected, setSelected] = useState<string>("source");

  const { data: project } = useSWR<Project>(["project", projectId], () =>
    getProject(projectId),
  );
  const { data: openIssues, isLoading: issuesLoading } = useSWR(
    ["pipeline-issues", projectId],
    () => listIssues(projectId, { state: "open", limit: 50, view: "summary" }),
  );
  const { data: openPrs, isLoading: prsLoading } = useSWR(
    ["pipeline-prs", projectId],
    () => listPRs(projectId, { state: "open", limit: 50, view: "summary" }),
  );

  const repoCount =
    project?.integrations?.filter((i) => i.integration_type === "github")
      .length ?? 0;
  const issueCount = openIssues?.issues?.length ?? 0;
  const prCount = openPrs?.prs?.length ?? 0;
  const draftPrs =
    openPrs?.prs?.filter((p) => "draft" in p && Boolean((p as { draft?: boolean }).draft))
      .length ?? 0;
  const loading = issuesLoading || prsLoading;

  const stages: Stage[] = useMemo(() => {
    const sourceStatus: StageStatus =
      repoCount > 0 ? "healthy" : "idle";
    const verifyStatus: StageStatus =
      prCount === 0 ? "idle" : draftPrs > 0 ? "warning" : "healthy";
    // Preview: open PRs imply preview activity when deploys are bound later
    const previewStatus: StageStatus =
      prCount > 0 ? "running" : "idle";
    const canaryStatus: StageStatus = "idle";
    const prodStatus: StageStatus = repoCount > 0 ? "healthy" : "idle";
    // Health: high open issue load is a soft signal until Sentry binds
    const healthStatus: StageStatus =
      issueCount >= 20 ? "warning" : repoCount > 0 ? "healthy" : "idle";

    return [
      {
        id: "source",
        label: "Source",
        description: "Linked repos & commits",
        icon: GitBranch,
        status: sourceStatus,
        metric: loading ? "…" : String(repoCount),
        detail:
          repoCount > 0
            ? `${repoCount} GitHub repo${repoCount === 1 ? "" : "s"} bound`
            : "Bind repos in Settings",
      },
      {
        id: "verify",
        label: "Verify",
        description: "CI checks & reviews",
        icon: ShieldCheck,
        status: verifyStatus,
        metric: loading ? "…" : String(prCount),
        detail:
          prCount > 0
            ? `${prCount} open PR${prCount === 1 ? "" : "s"}${draftPrs ? ` · ${draftPrs} draft` : ""}`
            : "No open PRs",
      },
      {
        id: "preview",
        label: "Preview",
        description: "Ephemeral environments",
        icon: FlaskConical,
        status: previewStatus,
        metric: loading ? "…" : prCount > 0 ? String(prCount) : "—",
        detail:
          prCount > 0
            ? "Open PRs — bind Railway for live preview status"
            : "Idle until a PR is open",
      },
      {
        id: "canary",
        label: "Canary",
        description: "Partial rollouts",
        icon: Activity,
        status: canaryStatus,
        metric: "—",
        detail: "Configure canary env in project bindings (coming soon)",
      },
      {
        id: "production",
        label: "Production",
        description: "Live deployments",
        icon: Rocket,
        status: prodStatus,
        metric: repoCount > 0 ? "main" : "—",
        detail:
          repoCount > 0
            ? "Track prod deploys when Railway/Vercel are bound"
            : "No production signal yet",
      },
      {
        id: "health",
        label: "Health",
        description: "SLO & error budget",
        icon: HeartPulse,
        status: healthStatus,
        metric: loading ? "…" : String(issueCount),
        detail:
          issueCount > 0
            ? `${issueCount} open issue${issueCount === 1 ? "" : "s"} (work load proxy)`
            : "No open issues · Sentry/uptime when bound",
      },
    ];
  }, [repoCount, prCount, draftPrs, issueCount, loading]);

  const active = stages.find((s) => s.id === selected) ?? stages[0];

  return (
    <div className="space-y-6 p-4 md:p-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="font-heading text-h3 text-text-primary">Pipeline</h1>
          <p className="mt-1 max-w-xl text-body-sm text-text-secondary">
            Delivery path for this project — stages, not vendors. Click a stage
            for detail. Wire Railway/Vercel bindings for live canary &amp; preview.
          </p>
        </div>
        <div className="flex gap-2">
          <Button asChild variant="outline" size="sm">
            <Link href={`${base}/work`}>Open Work</Link>
          </Button>
          <Button asChild variant="outline" size="sm">
            <Link href={`${base}/errors`}>Errors</Link>
          </Button>
        </div>
      </div>

      {/* Amazon-style horizontal strip */}
      <ol className="flex gap-0 overflow-x-auto pb-1">
        {stages.map((stage, index) => {
          const Icon = stage.icon;
          const isSelected = stage.id === selected;
          return (
            <li key={stage.id} className="flex min-w-[140px] flex-1 items-stretch">
              {index > 0 ? (
                <div
                  className="mx-1 hidden w-4 shrink-0 self-center border-t-2 border-border-default sm:block"
                  aria-hidden
                />
              ) : null}
              <button
                type="button"
                onClick={() => setSelected(stage.id)}
                className={cn(
                  "flex w-full flex-col gap-2 rounded-xl border bg-bg-surface p-3 text-left transition-colors",
                  "hover:border-border-strong",
                  isSelected
                    ? "border-foreground ring-1 ring-foreground/15"
                    : "border-border-default",
                )}
              >
                <div className="flex items-center gap-2">
                  <span
                    className={cn(
                      "inline-flex size-7 items-center justify-center rounded-md border",
                      STATUS_STYLES[stage.status],
                    )}
                  >
                    <Icon className="size-3.5" />
                  </span>
                  <span className="text-caption font-semibold uppercase tracking-wide text-text-secondary">
                    {stage.label}
                  </span>
                </div>
                <div className="font-mono text-body font-semibold text-text-primary">
                  {STATUS_LABEL[stage.status]}
                </div>
                <div className="font-mono text-caption text-text-tertiary">
                  {stage.metric}
                  <span className="mx-1 text-border-strong">·</span>
                  {stage.description}
                </div>
              </button>
            </li>
          );
        })}
      </ol>

      {/* Control / stage detail */}
      <div className="grid gap-4 lg:grid-cols-[1fr_280px]">
        <div className="rounded-xl border border-border-default bg-bg-surface p-4 md:p-5">
          <div className="text-caption font-semibold uppercase tracking-wide text-text-tertiary">
            Stage · {active.label}
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <Badge
              className={cn("border", STATUS_STYLES[active.status])}
              variant="outline"
            >
              {STATUS_LABEL[active.status]}
            </Badge>
            <span className="font-mono text-body-sm text-text-secondary">
              {active.detail}
            </span>
          </div>
          <p className="mt-3 text-body-sm text-text-secondary">
            Signals for this stage come from project data (repos, open PRs,
            issues). Deploy and uptime providers attach as metadata when bound —
            they do not become separate tabs.
          </p>
          <div className="mt-4 flex flex-wrap gap-2">
            {active.id === "source" || active.id === "verify" || active.id === "preview" ? (
              <Button asChild size="sm">
                <Link href={`${base}/work`}>View Work</Link>
              </Button>
            ) : null}
            {active.id === "health" ? (
              <Button asChild size="sm" variant="outline">
                <Link href={`${base}/errors`}>View Errors</Link>
              </Button>
            ) : null}
            <Button asChild size="sm" variant="outline">
              <Link href={`${base}/settings`}>Bindings / Settings</Link>
            </Button>
          </div>
        </div>

        <div className="rounded-xl border border-border-default bg-bg-surface p-4">
          <div className="text-caption font-semibold uppercase tracking-wide text-text-tertiary">
            Snapshot
          </div>
          <dl className="mt-3 space-y-2 text-body-sm">
            <div className="flex justify-between gap-2">
              <dt className="text-text-tertiary">Repos</dt>
              <dd className="font-mono text-text-primary">{repoCount}</dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-text-tertiary">Open issues</dt>
              <dd className="font-mono text-text-primary">{issueCount}</dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-text-tertiary">Open PRs</dt>
              <dd className="font-mono text-text-primary">{prCount}</dd>
            </div>
            <div className="flex justify-between gap-2">
              <dt className="text-text-tertiary">Draft PRs</dt>
              <dd className="font-mono text-text-primary">{draftPrs}</dd>
            </div>
          </dl>
        </div>
      </div>
    </div>
  );
}
