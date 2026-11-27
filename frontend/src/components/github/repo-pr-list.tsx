"use client";

import Link from "next/link";
import { ExternalLink } from "lucide-react";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { formatTimeAgo } from "@/lib/utils/time";
import type { GitHubPRState, GitHubPRSummary } from "@/lib/types";

interface RepoPRListProps {
  prs: GitHubPRSummary[];
  loading: boolean;
  loadingMore: boolean;
  hasMore: boolean;
  onLoadMore: () => void;
  error: string | null;
  onRetry: () => void;
  /** Filter-aware empty-state message, e.g. "No open PRs in owner/name". */
  emptyLabel?: string;
}

const STATE_BADGE: Record<GitHubPRState, string> = {
  open: "bg-surface-success text-surface-success-foreground border-surface-success-border",
  merged:
    "bg-surface-info text-surface-info-foreground border-surface-info-border",
  closed: "bg-surface-error text-surface-error-foreground border-surface-error-border",
};

/**
 * Org-wide PR list. Unlike `<PRList>` (which is project-scoped and owns its
 * own fetch + sync controls), this component is *presentational* — fetching
 * and pagination state live in the parent page so the URL query params can
 * drive everything.
 *
 * Distinct from the project view: each row carries a "Repo" column so the
 * firehose is readable, and PR detail navigates out to GitHub (we don't have
 * a project_id to scope the in-app PRDetail drawer against in the org view).
 */
export function RepoPRList({
  prs,
  loading,
  loadingMore,
  hasMore,
  onLoadMore,
  error,
  onRetry,
  emptyLabel = "No PRs found",
}: RepoPRListProps) {
  if (loading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="size-8 animate-spin rounded-full border-4 border-primary border-t-transparent" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <h3 className="text-lg font-medium text-surface-error-foreground">Error loading PRs</h3>
        <p className="mt-1 text-sm text-muted-foreground">{error}</p>
        <Button onClick={onRetry} className="mt-4" size="sm">
          Retry
        </Button>
      </div>
    );
  }

  if (prs.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center rounded-lg border border-dashed py-12 text-center">
        <p className="text-sm font-medium text-foreground">{emptyLabel}</p>
        <p className="mt-1 text-xs text-muted-foreground">
          Try a different repository or PR state.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {/* ── Mobile card list (< sm) ───────────────────────────────────────── */}
      <div className="flex flex-col divide-y rounded-lg border sm:hidden">
        {prs.map((pr) => (
          <PRCard key={pr.id} pr={pr} />
        ))}
      </div>

      {/* ── Desktop table (≥ sm) ─────────────────────────────────────────── */}
      <div className="hidden overflow-x-auto rounded-lg border bg-card sm:block">
        <table className="w-full min-w-[40rem]">
          <thead>
            <tr className="border-b bg-muted/50">
              <th className="px-4 py-2 text-left text-xs font-normal text-muted-foreground">
                Repo
              </th>
              <th className="px-4 py-2 text-left text-xs font-normal text-muted-foreground">
                #
              </th>
              <th className="px-4 py-2 text-left text-xs font-normal text-muted-foreground">
                Title
              </th>
              <th className="px-4 py-2 text-left text-xs font-normal text-muted-foreground">
                State
              </th>
              <th className="px-4 py-2 text-left text-xs font-normal text-muted-foreground">
                Author
              </th>
              <th className="px-4 py-2 text-left text-xs font-normal text-muted-foreground">
                Comments
              </th>
              <th className="px-4 py-2 text-left text-xs font-normal text-muted-foreground">
                Updated
              </th>
            </tr>
          </thead>
          <tbody>
            {prs.map((pr) => (
              <PRRow key={pr.id} pr={pr} />
            ))}
          </tbody>
        </table>
      </div>

      {hasMore && (
        <div className="flex justify-center">
          <Button
            onClick={onLoadMore}
            variant="outline"
            size="sm"
            disabled={loadingMore}
            className="feel-press"
          >
            {loadingMore ? "Loading…" : "Load more"}
          </Button>
        </div>
      )}
    </div>
  );
}

interface PRRowProps {
  pr: GitHubPRSummary;
}

/** Stacked card shown below the `sm` breakpoint (mobile). */
function PRCard({ pr }: PRRowProps) {
  const shortRepo = pr.repo_full_name.split("/")[1] ?? pr.repo_full_name;

  return (
    <a
      href={pr.url}
      target="_blank"
      rel="noopener noreferrer"
      className="flex flex-col gap-1.5 px-4 py-3 transition-bg-out hover:bg-accent/50"
    >
      {/* Title + draft pill */}
      <div className="flex items-start gap-2">
        <span className="flex-1 text-sm font-medium leading-snug feel-pretty">
          {pr.title}
        </span>
        {pr.draft && (
          <span className="mt-0.5 inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-3xs uppercase tracking-wide text-muted-foreground">
            Draft
          </span>
        )}
      </div>

      {/* Meta row: state badge · repo · author · updated */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span
          className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs ${STATE_BADGE[pr.state]}`}
        >
          {pr.state}
        </span>
        <span className="text-xs text-muted-foreground feel-tabular" title={pr.repo_full_name}>
          {shortRepo}#{pr.pr_number}
        </span>
        <div className="flex items-center gap-1.5">
          <Avatar className="size-4 feel-image-outline">
            {pr.author_avatar_url ? (
              <AvatarImage src={pr.author_avatar_url} alt="" />
            ) : null}
            <AvatarFallback>
              <span className="text-5xs">
                {pr.author_login.slice(0, 2).toUpperCase()}
              </span>
            </AvatarFallback>
          </Avatar>
          <span className="text-xs text-muted-foreground">{pr.author_login}</span>
        </div>
        {pr.updated_at_remote && (
          <span className="text-xs text-muted-foreground feel-tabular">
            {formatTimeAgo(pr.updated_at_remote)}
          </span>
        )}
      </div>
    </a>
  );
}

function PRRow({ pr }: PRRowProps) {
  const totalComments =
    pr.comment_count + pr.review_comment_count + pr.review_count;
  const commentsTitle =
    `${pr.comment_count} issue · ` +
    `${pr.review_comment_count} review · ` +
    `${pr.review_count} reviews`;
  const shortRepo = pr.repo_full_name.split("/")[1] ?? pr.repo_full_name;

  return (
    <tr className="border-b last:border-b-0 transition-bg-out hover:bg-accent/50">
      <td className="px-4 py-2 text-sm text-muted-foreground">
        <Link
          href={`/repos/${pr.repo_full_name.split("/").map(encodeURIComponent).join("/")}`}
          className="feel-tabular hover:text-foreground hover:underline"
          title={pr.repo_full_name}
        >
          {shortRepo}
        </Link>
      </td>
      <td className="px-4 py-2 text-sm text-muted-foreground feel-tabular">
        <a
          href={pr.url}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`Open PR #${pr.pr_number} in GitHub`}
          className="-mx-2 -my-2 inline-flex min-h-10 min-w-10 items-center gap-1 rounded-md p-2 transition-ink-out hover:text-foreground hover:underline"
        >
          #{pr.pr_number}
          <ExternalLink className="size-3" aria-hidden="true" />
        </a>
      </td>
      <td className="px-4 py-2 text-sm">
        <a
          href={pr.url}
          target="_blank"
          rel="noopener noreferrer"
          className="flex items-center gap-2 hover:underline"
        >
          <span className="font-medium feel-pretty">{pr.title}</span>
          {pr.draft && (
            <span className="inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-3xs uppercase tracking-wide text-muted-foreground">
              Draft
            </span>
          )}
        </a>
      </td>
      <td className="px-4 py-2 text-sm">
        <span
          className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs ${STATE_BADGE[pr.state]}`}
        >
          {pr.state}
        </span>
      </td>
      <td className="px-4 py-2 text-sm text-muted-foreground">
        <div className="flex items-center gap-2">
          <Avatar className="size-5 feel-image-outline">
            {pr.author_avatar_url ? (
              <AvatarImage src={pr.author_avatar_url} alt="" />
            ) : null}
            <AvatarFallback>
              <span className="text-4xs">
                {pr.author_login.slice(0, 2).toUpperCase()}
              </span>
            </AvatarFallback>
          </Avatar>
          <span>{pr.author_login}</span>
        </div>
      </td>
      <td
        className="px-4 py-2 text-sm text-muted-foreground feel-tabular"
        title={commentsTitle}
      >
        {totalComments}
      </td>
      <td className="px-4 py-2 text-sm text-muted-foreground feel-tabular">
        {pr.updated_at_remote ? formatTimeAgo(pr.updated_at_remote) : "-"}
      </td>
    </tr>
  );
}
