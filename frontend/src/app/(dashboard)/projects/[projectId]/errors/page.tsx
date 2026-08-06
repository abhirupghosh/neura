"use client";

import { useParams } from "next/navigation";
import { AlertTriangle } from "lucide-react";
import { EmptyState } from "@/components/ui/empty-state";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

type ErrorSeverity = "critical" | "high" | "medium" | "low";

/** Placeholder shell — replace with live error feed when backend lands. */
const MOCK_ERRORS: Array<{
  id: string;
  title: string;
  severity: ErrorSeverity;
  source: string;
  seenAt: string;
  count: number;
}> = [];

const SEVERITY_BADGE: Record<ErrorSeverity, string> = {
  critical: "danger",
  high: "warning",
  medium: "info",
  low: "muted",
};

export default function ErrorsPage() {
  const params = useParams();
  const projectId = params.projectId as string;

  return (
    <div className="space-y-6 p-4 md:p-6">
      <div>
        <h1 className="font-heading text-h3 text-text-primary">Errors</h1>
        <p className="mt-1 text-body-sm text-text-secondary">
          Unified error surface for deploy, runtime, and agent failures.
          Project {projectId.slice(0, 8)}…
        </p>
      </div>

      {MOCK_ERRORS.length === 0 ? (
        <EmptyState
          icon={AlertTriangle}
          title="No errors right now"
          description="CI failures, preview/canary/prod deploy fails, and uptime/Sentry incidents land here in one list — severity first, vendor as metadata chips only."
        />
      ) : (
        <ul className="divide-y divide-border-default rounded-xl border border-border-default bg-bg-surface">
          {MOCK_ERRORS.map((err) => (
            <li
              key={err.id}
              className="flex flex-wrap items-center gap-3 px-4 py-3"
            >
              <Badge
                variant={
                  SEVERITY_BADGE[err.severity] as
                    | "danger"
                    | "warning"
                    | "info"
                    | "muted"
                }
                className="capitalize"
              >
                {err.severity}
              </Badge>
              <div className="min-w-0 flex-1">
                <p className="truncate text-body-sm font-medium text-text-primary">
                  {err.title}
                </p>
                <p className="text-caption text-text-secondary">
                  {err.source} · seen {err.seenAt}
                </p>
              </div>
              <span
                className={cn(
                  "rounded-full bg-bg-muted px-2 py-0.5 text-caption text-text-secondary",
                )}
              >
                ×{err.count}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
