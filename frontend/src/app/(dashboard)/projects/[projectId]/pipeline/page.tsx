"use client";

import { useParams } from "next/navigation";
import { cn } from "@/lib/utils";
import {
  Activity,
  FlaskConical,
  GitBranch,
  HeartPulse,
  Rocket,
  ShieldCheck,
} from "lucide-react";

/**
 * Amazon-style deployment pipeline stage strip.
 * Counts are placeholder until wired to real PR/deploy metrics.
 */
const STAGES = [
  {
    id: "source",
    label: "Source",
    description: "Linked repos & commits",
    icon: GitBranch,
    status: "healthy" as const,
    metric: "—",
  },
  {
    id: "verify",
    label: "Verify",
    description: "CI checks & reviews",
    icon: ShieldCheck,
    status: "healthy" as const,
    metric: "—",
  },
  {
    id: "preview",
    label: "Preview",
    description: "Ephemeral environments",
    icon: FlaskConical,
    status: "idle" as const,
    metric: "—",
  },
  {
    id: "canary",
    label: "Canary",
    description: "Partial rollouts",
    icon: Activity,
    status: "idle" as const,
    metric: "—",
  },
  {
    id: "production",
    label: "Production",
    description: "Live deployments",
    icon: Rocket,
    status: "healthy" as const,
    metric: "—",
  },
  {
    id: "health",
    label: "Health",
    description: "SLO & error budget",
    icon: HeartPulse,
    status: "healthy" as const,
    metric: "—",
  },
];

const STATUS_STYLES: Record<string, string> = {
  healthy: "border-tone-success-text/30 bg-tone-success-bg text-tone-success-text",
  warning: "border-tone-warning-text/30 bg-tone-warning-bg text-tone-warning-text",
  error: "border-tone-danger-text/30 bg-tone-danger-bg text-tone-danger-text",
  idle: "border-border-default bg-bg-muted text-text-secondary",
};

export default function PipelinePage() {
  const params = useParams();
  const projectId = params.projectId as string;

  return (
    <div className="space-y-6 p-4 md:p-6">
      <div>
        <h1 className="font-heading text-h3 text-text-primary">Pipeline</h1>
        <p className="mt-1 text-body-sm text-text-secondary">
          Deployment stages for this project. Metrics wire up as the deployment
          plane lands — stage strip is structural for now.
        </p>
      </div>

      <ol className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
        {STAGES.map((stage, index) => {
          const Icon = stage.icon;
          return (
            <li
              key={stage.id}
              className={cn(
                "relative flex flex-col gap-3 rounded-xl border border-border-default bg-bg-surface p-4",
                "feel-lift",
              )}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="flex size-9 items-center justify-center rounded-lg bg-bg-muted text-text-primary">
                  <Icon className="size-4" aria-hidden />
                </div>
                <span
                  className={cn(
                    "rounded-full border px-2 py-0.5 text-caption font-medium capitalize",
                    STATUS_STYLES[stage.status],
                  )}
                >
                  {stage.status}
                </span>
              </div>
              <div>
                <div className="flex items-baseline gap-2">
                  <span className="text-caption font-medium text-text-tertiary">
                    {String(index + 1).padStart(2, "0")}
                  </span>
                  <h2 className="text-body font-medium text-text-primary">
                    {stage.label}
                  </h2>
                </div>
                <p className="mt-1 text-caption text-text-secondary">
                  {stage.description}
                </p>
              </div>
              <div className="mt-auto border-t border-border-subtle pt-3 text-caption text-text-tertiary">
                Project {projectId.slice(0, 8)} · {stage.metric}
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
