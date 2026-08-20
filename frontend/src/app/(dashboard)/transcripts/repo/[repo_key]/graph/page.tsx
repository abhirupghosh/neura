"use client";

import { useParams } from "next/navigation";

import { UNATTRIBUTED_REPO_KEY, useTelemetryRepos } from "@/lib/api/telemetry";

import { TelemetryGraphPage } from "../../../_components/graph-page";

export default function RepoGraphPage() {
  const params = useParams<{ repo_key: string }>();
  const repoKey = decodeURIComponent(params?.repo_key ?? "");
  const { data } = useTelemetryRepos();
  const repo = data?.repos.find((row) => row.repo_key === repoKey);
  const label = repo?.repo_full_name || repoKey;
  const isUnattributed = repoKey === UNATTRIBUTED_REPO_KEY;
  return (
    <TelemetryGraphPage
      backHref={`/transcripts/repo/${encodeURIComponent(repoKey)}`}
      backLabel="Back to repo"
      title={isUnattributed ? "Graph · Unattributed" : `Graph · ${label}`}
      subtitle="Twin reconstruction across sessions in this repository."
      repoKey={isUnattributed ? undefined : repoKey}
    />
  );
}
