"use client";

/**
 * `/transcripts`, repo-grouped landing for laptop-telemetry sessions
 * (NEURA-657). The flat list that used to live here now lives at
 * `/transcripts/all`; click a repo card to drill into
 * `/transcripts/repo/[repo_key]`.
 *
 * The backend `/api/proxy/telemetry/repos` endpoint (NEURA-656) returns
 * one row per derived repo for the caller. When that endpoint isn't
 * deployed yet we render a friendly "rolling out" state pointing at the
 * flat list.
 */

import Link from "next/link";
import {
  Activity,
  ArrowRight,
  Boxes,
  ExternalLink,
  FolderGit2,
  MessageSquareText,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  UNATTRIBUTED_REPO_KEY,
  useTelemetryRepos,
  type TelemetryRepo,
  type TelemetryTool,
} from "@/lib/api/telemetry";
import { formatRelative } from "@/lib/format-relative";
import { cn } from "@/lib/utils";

import { TranscriptsTabs } from "./_components/transcripts-tabs";

const INSTALL_DOC_URL =
  "https://github.com/abhirupghosh/code-telemetry/blob/main/docs/install-mac.md";

export default function TranscriptsPage() {
  const { data, error, isLoading } = useTelemetryRepos();

  // Split out the unattributed bucket so it doesn't clutter the grid.
  const allRepos = data?.repos ?? [];
  const repos = allRepos.filter((r) => r.repo_key !== UNATTRIBUTED_REPO_KEY);
  const unattributed = allRepos.find(
    (r) => r.repo_key === UNATTRIBUTED_REPO_KEY,
  );

  return (
    <div className="flex h-full flex-col gap-4">
      {/* Header */}
      <div className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Transcripts</h1>
          <p className="text-sm text-muted-foreground">
            Coding sessions from Claude Code, Codex, and Grok, grouped by the
            repository they came from.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <Link
            href="/transcripts/graph"
            className="inline-flex items-center gap-1 text-sm font-medium text-primary underline-offset-4 hover:underline"
          >
            <Boxes className="size-3.5" />
            Graph
          </Link>
          <Link
            href="/transcripts/all"
            className="text-sm font-medium text-primary underline-offset-4 hover:underline"
          >
            View all sessions →
          </Link>
        </div>
      </div>

      <TranscriptsTabs />

      <ScrollArea className="flex-1">
        {error ? (
          error.status === 404 ? (
            <RolloutState />
          ) : (
            <ErrorState message={error.message} />
          )
        ) : isLoading ? (
          <GridSkeleton />
        ) : repos.length === 0 && !unattributed ? (
          <EmptyState />
        ) : (
          <div className="space-y-6">
            {repos.length > 0 && (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {repos.map((repo) => (
                  <RepoCard key={repo.repo_key} repo={repo} />
                ))}
              </div>
            )}
            {unattributed && <UnattributedCard repo={unattributed} />}
          </div>
        )}
      </ScrollArea>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Repo card
// ---------------------------------------------------------------------------

function RepoCard({ repo }: { repo: TelemetryRepo }) {
  const lastEventAt = repo.last_event_at ? new Date(repo.last_event_at) : null;
  // Canonical identity is only trustworthy when the backend matched the
  // derived key to exactly one repo. `ambiguous` means >1 candidate, so we
  // fall back to the bare derived key with an "ambiguous" badge.
  const isCanonical = repo.matched && !repo.ambiguous && !!repo.repo_full_name;
  const drillHref = `/transcripts/repo/${encodeURIComponent(repo.repo_key)}`;

  return (
    <Card className="group/card relative h-full transition-colors hover:border-primary/50 hover:bg-accent/30 focus-within:border-primary">
      <CardHeader className="pb-2">
        <div className="flex items-start justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <FolderGit2 className="size-4 shrink-0 text-muted-foreground" />
            <div className="min-w-0">
              {isCanonical && repo.repo_owner ? (
                <span className="block truncate text-[11px] leading-tight text-muted-foreground">
                  {repo.repo_owner}/
                </span>
              ) : null}
              <CardTitle className="truncate text-base">
                <Link
                  href={drillHref}
                  className="rounded-sm outline-none after:absolute after:inset-0 hover:underline focus-visible:underline"
                  data-testid="transcripts-repo-card"
                >
                  {isCanonical && repo.repo_full_name
                    ? repo.repo_full_name.split("/").slice(1).join("/") ||
                      repo.repo_full_name
                    : repo.repo_key}
                </Link>
              </CardTitle>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            {isCanonical && repo.repo_full_name ? (
              <a
                href={`https://github.com/${repo.repo_full_name}`}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={`Open ${repo.repo_full_name} on GitHub`}
                className="relative z-10 inline-flex size-6 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground active:scale-[0.96]"
                style={{
                  transitionProperty: "background-color, color, transform",
                  transitionDuration: "120ms",
                }}
              >
                <ExternalLink aria-hidden className="size-3.5" />
              </a>
            ) : (
              <UnmatchedBadge ambiguous={repo.ambiguous} />
            )}
            <ArrowRight className="size-4 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover/card:opacity-100" />
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-2">
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <span style={{ fontVariantNumeric: "tabular-nums" }}>
            {repo.session_count}{" "}
            {repo.session_count === 1 ? "session" : "sessions"}
          </span>
          {lastEventAt && (
            <>
              <span aria-hidden>·</span>
              <span title={lastEventAt.toLocaleString()}>
                {formatRelative(lastEventAt)}
              </span>
            </>
          )}
        </div>
        <div className="flex flex-wrap gap-1">
          {repo.tools.map((tool) => (
            <ToolBadge key={tool} tool={tool} />
          ))}
        </div>
      </CardContent>
    </Card>
  );
}

/**
 * Subtle text badge shown when the backend couldn't resolve the derived
 * repo key to a single canonical GitHub repo. Text-labelled (not
 * colour-only) so the distinction is conveyed without relying on hue.
 */
function UnmatchedBadge({ ambiguous }: { ambiguous: boolean }) {
  return (
    <Badge
      variant="outline"
      className="border-muted-foreground/30 text-[10px] font-medium uppercase tracking-wide text-muted-foreground"
      title={
        ambiguous
          ? "This key matched more than one repo; pick the right one to link it."
          : "We couldn't match this key to a known GitHub repo."
      }
    >
      {ambiguous ? "ambiguous" : "unmatched"}
    </Badge>
  );
}

function UnattributedCard({ repo }: { repo: TelemetryRepo }) {
  const lastEventAt = repo.last_event_at ? new Date(repo.last_event_at) : null;
  return (
    <div className="space-y-2">
      <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
        Unattributed
      </p>
      <Link
        href={`/transcripts/repo/${encodeURIComponent(UNATTRIBUTED_REPO_KEY)}`}
        className="group block focus:outline-none"
        data-testid="transcripts-unattributed-card"
      >
        <Card className="border-dashed transition-colors group-hover:border-primary/50 group-hover:bg-accent/30">
          <CardHeader className="pb-2">
            <div className="flex items-start justify-between gap-2">
              <CardTitle className="text-base">Unattributed sessions</CardTitle>
              <ArrowRight className="size-4 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
            </div>
          </CardHeader>
          <CardContent className="space-y-2">
            <p className="text-xs text-muted-foreground">
              Sessions where we couldn&apos;t identify the repo, usually from
              cwds outside a git checkout.
            </p>
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <span>
                {repo.session_count}{" "}
                {repo.session_count === 1 ? "session" : "sessions"}
              </span>
              {lastEventAt && (
                <>
                  <span aria-hidden>·</span>
                  <span title={lastEventAt.toLocaleString()}>
                    {formatRelative(lastEventAt)}
                  </span>
                </>
              )}
            </div>
          </CardContent>
        </Card>
      </Link>
    </div>
  );
}

function ToolBadge({ tool }: { tool: TelemetryTool }) {
  const className =
    tool === "claude"
      ? "border-primary/30 bg-primary/10 text-primary"
      : "border-surface-info-border bg-surface-info text-surface-info-foreground";
  return (
    <Badge variant="outline" className={cn("text-xs capitalize", className)}>
      {tool}
    </Badge>
  );
}

// ---------------------------------------------------------------------------
// States
// ---------------------------------------------------------------------------

function GridSkeleton() {
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {Array.from({ length: 6 }).map((_, i) => (
        <Card key={i}>
          <CardHeader className="pb-2">
            <div className="h-5 w-40 animate-pulse rounded bg-muted" />
          </CardHeader>
          <CardContent className="space-y-2">
            <div className="h-3 w-32 animate-pulse rounded bg-muted" />
            <div className="h-5 w-20 animate-pulse rounded bg-muted" />
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function EmptyState() {
  return (
    <Card>
      <CardContent className="flex flex-col items-center justify-center gap-3 py-16 text-center">
        <div className="flex size-16 items-center justify-center rounded-2xl bg-primary/10">
          <MessageSquareText className="size-8 text-primary" />
        </div>
        <h2 className="text-base font-semibold">No repos identified yet</h2>
        <p className="max-w-md text-sm text-muted-foreground">
          Sessions from your Claude, Codex, and Grok daemons will appear here
          once the server has enriched them with repo info. If you just
          installed the daemon, hold tight, new events get repo info on the next
          ingest.
        </p>
        <div className="flex items-center gap-3 pt-1">
          <Button asChild variant="outline" size="sm">
            <Link href="/transcripts/all">View all sessions</Link>
          </Button>
          <a
            href={INSTALL_DOC_URL}
            target="_blank"
            rel="noreferrer"
            className="text-sm font-medium text-primary underline-offset-4 hover:underline"
          >
            Install instructions →
          </a>
        </div>
      </CardContent>
    </Card>
  );
}

function RolloutState() {
  return (
    <Card>
      <CardContent className="flex flex-col items-center justify-center gap-3 py-16 text-center">
        <div className="flex size-16 items-center justify-center rounded-2xl bg-primary/10">
          <FolderGit2 className="size-8 text-primary" />
        </div>
        <h2 className="text-base font-semibold">
          Repo grouping is rolling out
        </h2>
        <p className="max-w-md text-sm text-muted-foreground">
          The repo-grouped view ships in two PRs, this is the frontend half.
          Check back shortly. In the meantime, you can still see every session
          in the flat list.
        </p>
        <Button asChild variant="outline" size="sm">
          <Link href="/transcripts/all">View all sessions</Link>
        </Button>
      </CardContent>
    </Card>
  );
}

function ErrorState({ message }: { message: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-16 text-center">
      <Activity className="size-8 text-destructive" />
      <p className="text-sm font-medium">Failed to load repos</p>
      <p className="max-w-sm text-xs text-muted-foreground break-all">
        {message}
      </p>
    </div>
  );
}
