"use client";

import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { CodeSpace3D } from "./code-space-3d";

export function TelemetryGraphPage({
  backHref,
  backLabel,
  title,
  subtitle,
  sessionId,
  repoKey,
}: {
  backHref: string;
  backLabel: string;
  title: string;
  subtitle?: string;
  sessionId?: string;
  repoKey?: string;
}) {
  return (
    <div
      className="flex h-full min-h-0 flex-col gap-3 p-4 md:p-6"
      data-testid="telemetry-graph-page"
    >
      <header className="shrink-0 space-y-1">
        <Link
          href={backHref}
          className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="size-3" />
          {backLabel}
        </Link>
        <h1 className="text-xl font-semibold">{title}</h1>
        {subtitle ? <p className="text-sm text-muted-foreground">{subtitle}</p> : null}
      </header>
      <div className="min-h-0 flex-1">
        <CodeSpace3D sessionId={sessionId} repoKey={repoKey} fill />
      </div>
    </div>
  );
}
