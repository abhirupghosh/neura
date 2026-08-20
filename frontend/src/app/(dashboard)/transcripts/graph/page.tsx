"use client";

import Link from "next/link";
import { useMemo } from "react";

import { UNATTRIBUTED_REPO_KEY, useTelemetryRepos } from "@/lib/api/telemetry";

import { TelemetryGraphPage } from "../_components/graph-page";

export default function TranscriptsGraphHubPage() {
  const { data } = useTelemetryRepos();
  const repos = useMemo(
    () => (data?.repos ?? []).filter((row) => row.repo_key !== UNATTRIBUTED_REPO_KEY),
    [data?.repos],
  );
  const first = repos[0];
  return (
    <div className="flex h-full min-h-0 flex-col">
      {repos.length > 1 ? (
        <nav
          className="flex shrink-0 flex-wrap gap-2 px-4 pt-4 md:px-6"
          aria-label="Repo graphs"
        >
          {repos.slice(0, 12).map((row) => (
            <Link
              key={row.repo_key}
              href={`/transcripts/repo/${encodeURIComponent(row.repo_key)}/graph`}
              className="rounded-md border px-2 py-1 font-mono text-[11px] text-muted-foreground hover:text-foreground"
            >
              {row.repo_full_name || row.repo_key}
            </Link>
          ))}
        </nav>
      ) : null}
      <div className="min-h-0 flex-1">
        <TelemetryGraphPage
          backHref="/transcripts"
          backLabel="Back to transcripts"
          title={first ? `Graph · ${first.repo_full_name || first.repo_key}` : "Graph"}
          subtitle="Twin reconstruction for the most recently active repository."
          repoKey={first?.repo_key}
        />
      </div>
    </div>
  );
}
