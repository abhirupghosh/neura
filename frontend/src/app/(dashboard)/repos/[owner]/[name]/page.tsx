"use client";

/**
 * Per-repo hub: coding transcripts, GitNexus graph (nightly snapshot),
 * and PRs for one owner/name.
 */

import { Suspense, useMemo, type CSSProperties } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Boxes, ExternalLink, GitPullRequest, MessageSquareText } from "lucide-react";
import useSWR from "swr";

import { Badge } from "@/components/ui/badge";
import { getRepoHub, listAllPRs } from "@/lib/api/github";
import { useTelemetryRepos } from "@/lib/api/telemetry";
import { cn } from "@/lib/utils";
import { RepoPRList } from "@/components/github/repo-pr-list";
import {
  foldedRunCount,
  repoFacetCount,
  repoFacetCountTitle,
} from "../../../transcripts/_components/session-facets";
import { SessionsList } from "../../../transcripts/_components/sessions-list";
import type { GitnexusSnapshot, RepoHub } from "@/lib/types";

type HubTab = "transcripts" | "graph" | "prs";

const TABS: { id: HubTab; label: string; icon: typeof MessageSquareText }[] = [
  { id: "transcripts", label: "Transcripts", icon: MessageSquareText },
  { id: "graph", label: "Graph", icon: Boxes },
  { id: "prs", label: "PRs", icon: GitPullRequest },
];

function parseTab(raw: string | null): HubTab {
  if (raw === "graph" || raw === "prs" || raw === "transcripts") return raw;
  return "transcripts";
}

function gitnexusClusterCount(snapshot: GitnexusSnapshot): number {
  const raw = snapshot.stats?.communities;
  const clusters = Array.isArray(snapshot.clusters) ? snapshot.clusters : [];
  return typeof raw === "number" ? raw : clusters.length;
}

export default function RepoHubPage() {
  return (
    <Suspense fallback={<div className="h-24 animate-pulse rounded-md bg-muted/40" />}>
      <RepoHubPageInner />
    </Suspense>
  );
}

function RepoHubPageInner() {
  const params = useParams<{ owner: string; name: string }>();
  const owner = decodeURIComponent(params?.owner ?? "");
  const name = decodeURIComponent(params?.name ?? "");
  const fullName = `${owner}/${name}`;
  const router = useRouter();
  const searchParams = useSearchParams();
  const tab = parseTab(searchParams.get("tab"));

  const { data: hub, error: hubError, isLoading } = useSWR<RepoHub>(
    owner && name ? ["repo-hub", fullName] : null,
    () => getRepoHub(owner, name),
  );
  const { data: telemetryRepos, isLoading: reposLoading } = useTelemetryRepos();
  const telemetry = telemetryRepos?.repos.find(
    (row) => row.repo_full_name === fullName || row.repo_key === fullName,
  );
  // `GET /telemetry/sessions?repo_key=` matches `telemetry_sessions.repo_name`,
  // the cwd-derived bare directory name (`~/code/<repo>` → `<repo>`) — never
  // `owner/name`. Keying the list on `fullName` is what made the header count
  // and the list disagree, so prefer the rollup's own `repo_key`.
  const telemetryRepoKey = telemetry?.repo_key ?? fullName;

  const setTab = (next: HubTab) => {
    const paramsNext = new URLSearchParams(searchParams.toString());
    if (next === "transcripts") paramsNext.delete("tab");
    else paramsNext.set("tab", next);
    const qs = paramsNext.toString();
    router.replace(qs ? `/repos/${owner}/${name}?${qs}` : `/repos/${owner}/${name}`, {
      scroll: false,
    });
  };

  const htmlUrl = hub?.repo?.html_url || `https://github.com/${fullName}`;
  const openPrCount = hub?.repo?.open_pr_count;

  return (
    <div className="flex h-full flex-col gap-4">
      <div>
        <nav className="mb-1 flex items-center gap-1.5 text-xs text-muted-foreground">
          <Link href="/repos" className="hover:text-foreground hover:underline underline-offset-4">
            Repositories
          </Link>
          <span aria-hidden>›</span>
          <span className="truncate text-foreground">{fullName}</span>
        </nav>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="truncate text-xl font-semibold">{name || fullName}</h1>
          <a
            href={htmlUrl}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={`Open ${fullName} on GitHub`}
            className="inline-flex size-7 items-center justify-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <ExternalLink className="size-4" aria-hidden />
          </a>
        </div>
        <p className="text-sm text-muted-foreground">
          {hub?.repo?.description || "Coding sessions, GitNexus graph, and PRs for this repository."}
        </p>
        <div className="mt-2 flex flex-wrap gap-2 text-xs text-muted-foreground">
          {telemetry ? (
            // The count the Transcripts tab can actually reach. The list
            // below rolls subagent runs under their parent, so printing the
            // all-in `session_count` here put "705 sessions" above a list
            // that tops out at the parent subset. The folded remainder is
            // still disclosed, just not as the headline number.
            <span
              data-testid="repo-hub-session-count"
              title={repoFacetCountTitle(telemetry)}
            >
              {repoFacetCount(telemetry)}{" "}
              {repoFacetCount(telemetry) === 1 ? "session" : "sessions"}
              {foldedRunCount(telemetry) > 0 ? (
                <span className="text-muted-foreground/70">
                  {" "}
                  (+{foldedRunCount(telemetry)} agent runs)
                </span>
              ) : null}
            </span>
          ) : null}
          {openPrCount != null ? <span>{openPrCount} open PRs</span> : null}
          {hub?.gitnexus ? (
            <span>
              GitNexus {gitnexusClusterCount(hub.gitnexus)} clusters
            </span>
          ) : (
            <span>GitNexus index pending</span>
          )}
        </div>
      </div>

      {hubError ? (
        <div className="rounded-md border px-3 py-2 text-sm text-muted-foreground">
          Could not load this repository from the GitHub App list. Transcripts below still
          filter by {fullName}.
        </div>
      ) : isLoading ? (
        <div className="h-8 animate-pulse rounded-md bg-muted/40" />
      ) : null}

      <div className="flex items-center gap-1 border-b text-sm" role="tablist" aria-label="Repository sections">
        {TABS.map((item) => {
          const Icon = item.icon;
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              data-testid={`repo-hub-tab-${item.id}`}
              onClick={() => setTab(item.id)}
              className={cn(
                "relative inline-flex h-10 items-center gap-1.5 px-4 font-medium",
                active ? "text-foreground" : "text-muted-foreground hover:text-foreground/80",
              )}
            >
              <Icon className="size-3.5" aria-hidden />
              {item.label}
              <span
                aria-hidden
                className="fade-var absolute -bottom-px left-3 right-3 h-0.5 rounded-full bg-foreground"
                style={{ "--fade": active ? 1 : 0 } as CSSProperties}
              />
            </button>
          );
        })}
      </div>

      {tab === "transcripts" ? (
        reposLoading ? (
          // The rollup is what resolves the telemetry key; mounting the list
          // before it settles would fetch against the wrong `owner/name` key.
          <div className="h-8 animate-pulse rounded-md bg-muted/40" />
        ) : (
          <SessionsList
            repoKey={telemetryRepoKey}
            emptyHeading={
              telemetry && repoFacetCount(telemetry) > 0
                ? "No sessions match these filters"
                : "No coding sessions on this repo yet"
            }
            emptyBody={
              <p>
                Sessions the telemetry daemon tags with {fullName} will show up here, from every
                host.
              </p>
            }
          />
        )
      ) : null}
      {tab === "graph" ? <GitnexusPanel snapshot={hub?.gitnexus ?? null} repo={fullName} /> : null}
      {tab === "prs" ? <RepoPrsPanel repo={fullName} /> : null}
    </div>
  );
}

function GitnexusPanel({
  snapshot,
  repo,
}: {
  snapshot: GitnexusSnapshot | null;
  repo: string;
}) {
  if (!snapshot) {
    return (
      <div
        className="rounded-lg border border-dashed px-4 py-12 text-center"
        data-testid="repo-hub-gitnexus-empty"
      >
        <p className="text-sm font-medium">No GitNexus index yet</p>
        <p className="mt-1 text-xs text-muted-foreground">
          Neura indexes each GitHub App repo overnight. {repo} will show clusters and
          execution flows here after the first successful run.
        </p>
      </div>
    );
  }

  const clusters = Array.isArray(snapshot.clusters) ? snapshot.clusters.slice(0, 80) : [];
  const processes = Array.isArray(snapshot.processes) ? snapshot.processes : [];
  const nodeCount = snapshot.stats?.nodes;
  return (
    <div className="space-y-4" data-testid="repo-hub-gitnexus">
      <p className="text-xs text-muted-foreground">
        Indexed {new Date(snapshot.indexed_at).toLocaleString()}
        {snapshot.last_commit ? ` · ${snapshot.last_commit.slice(0, 7)}` : ""}
        {typeof nodeCount === "number" ? ` · ${nodeCount} symbols` : ""}
      </p>
      <div className="flex flex-wrap gap-2">
        {clusters.map((cluster) => (
          <Badge
            key={String(cluster.name ?? cluster.id ?? JSON.stringify(cluster))}
            variant="outline"
            className="max-w-full min-w-0"
          >
            <span className="min-w-0 truncate font-normal">
              {String(cluster.name ?? "cluster")}
              {cluster.size != null ? ` · ${cluster.size}` : ""}
            </span>
          </Badge>
        ))}
      </div>
      {processes.length > 0 ? (
        <div>
          <h2 className="mb-2 text-sm font-medium">Processes</h2>
          <ul className="space-y-1 text-sm text-muted-foreground">
            {processes.slice(0, 40).map((proc) => (
              <li key={String(proc.name)}>{String(proc.name)}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

function RepoPrsPanel({ repo }: { repo: string }) {
  const { data, error, isLoading, mutate } = useSWR(["repo-hub-prs", repo], () =>
    listAllPRs({ repo, state: "open", view: "summary", limit: 20 }),
  );
  const prs = useMemo(() => data?.prs ?? [], [data]);
  return (
    <RepoPRList
      prs={prs}
      loading={isLoading}
      loadingMore={false}
      hasMore={Boolean(data?.next_cursor)}
      onLoadMore={() => undefined}
      error={error instanceof Error ? error.message : null}
      onRetry={() => {
        void mutate();
      }}
      emptyLabel={`No open PRs in ${repo}`}
    />
  );
}
