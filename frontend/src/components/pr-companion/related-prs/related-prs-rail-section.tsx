"use client";

/**
 * Drop-in replacement for the previous static "Related PRs" rail slot in
 * `pr-companion-page.tsx`. Reads the Linear identifiers attached to the
 * current PR's `linked_work`, fans out one fetch per identifier via
 * `useRelatedPRs`, and renders the merged list inline.
 *
 * Visual contract matches the surrounding `SourceRailSection`:
 *   - same dashed-border empty state
 *   - same `border-b` section header with title + count
 *   - PR rows lean on the stack sidebar's `StatePill` styling for parity
 *
 * Visibility rules:
 *   - Zero Linear identifiers linked  -> render NOTHING (avoid an empty
 *     rail with no signal). The companion page hides the wrapper entirely
 *     in that case by passing `linkedIdentifiers=[]`.
 *   - Linear linked but zero related PRs -> show an empty-state message
 *     ("No other PRs linked...").
 *   - Loading -> 2-3 skeleton rows.
 */

import { CheckCircle2, GitMerge, GitPullRequest, XCircle } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { RelatedPR } from "@/lib/api/pr-diff";

import { useRelatedPRs } from "./use-related-prs";

const SECTION_ID = "source-rail-related-prs";

export interface RelatedPRsRailSectionProps {
  /** Linear identifiers linked to the current PR (validated upstream). */
  linkedIdentifiers: ReadonlyArray<string>;
  /** Lowercased `${owner}/${repo}#${number}` key for the current PR. */
  currentPRKey: string;
}

export function RelatedPRsRailSection({
  linkedIdentifiers,
  currentPRKey,
}: RelatedPRsRailSectionProps) {
  const { data, isLoading, error } = useRelatedPRs({
    linearIdentifiers: linkedIdentifiers,
    currentPRKey,
    state: "open",
  });

  const items = data ?? [];

  return (
    <section
      aria-labelledby={`${SECTION_ID}-heading`}
      data-testid={SECTION_ID}
      className="min-w-0"
    >
      <div className="flex items-center justify-between gap-3 border-b pb-2">
        <div className="flex min-w-0 items-center gap-2">
          <GitPullRequest className="size-4 shrink-0 text-muted-foreground" aria-hidden />
          <h3
            id={`${SECTION_ID}-heading`}
            className="truncate text-sm font-semibold"
          >
            Related PRs
          </h3>
        </div>
        <span className="shrink-0 text-xs text-muted-foreground">
          {isLoading ? "..." : items.length}
        </span>
      </div>

      {isLoading ? (
        <RelatedPRsSkeleton />
      ) : error && items.length === 0 ? (
        <p
          className="mt-2 rounded-md border border-dashed border-surface-error-border px-3 py-4 text-sm text-surface-error-foreground"
          role="status"
        >
          Could not load related PRs.
        </p>
      ) : items.length > 0 ? (
        <div className="mt-2 space-y-2">
          {items.map((pr) => (
            <RelatedPRRow key={`${pr.repo_owner}/${pr.repo_name}#${pr.pr_number}`} pr={pr} />
          ))}
        </div>
      ) : (
        <p className="mt-2 rounded-md border border-dashed px-3 py-4 text-sm text-muted-foreground">
          No other PRs linked to this ticket.
        </p>
      )}
    </section>
  );
}

function RelatedPRRow({ pr }: { pr: RelatedPR }) {
  const avatarUrl = pr.author_login
    ? `https://github.com/${encodeURIComponent(pr.author_login)}.png?size=40`
    : null;
  return (
    <a
      href={pr.html_url}
      target="_blank"
      rel="noreferrer"
      className="block rounded-md border bg-background px-3 py-2.5 transition-colors hover:bg-accent"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 items-start gap-2">
          <GitPullRequest
            className="mt-0.5 size-3.5 shrink-0 text-muted-foreground"
            aria-hidden
          />
          <div className="min-w-0">
            <p className="truncate text-sm font-medium">
              <span className="text-muted-foreground">#{pr.pr_number}</span>{" "}
              {pr.title}
            </p>
            <p className="mt-1 truncate text-xs text-muted-foreground">
              {pr.repo_owner}/{pr.repo_name}
              {pr.author_login ? ` - by ${pr.author_login}` : ""}
            </p>
          </div>
        </div>
        <RelatedStatePill state={pr.state} />
      </div>
      {avatarUrl ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={avatarUrl}
          alt=""
          aria-hidden
          className="sr-only"
          // Preload only — avatar is decorative; surfaced via the author
          // login text above. Kept here so future visual refresh can swap
          // the line for the avatar without another network round-trip.
        />
      ) : null}
    </a>
  );
}

function RelatedStatePill({ state }: { state: RelatedPR["state"] }) {
  if (state === "merged") {
    return (
      <Badge
        variant="outline"
        className="shrink-0 border-surface-info-border text-[10px] text-surface-info-foreground"
      >
        <GitMerge className="mr-0.5 size-3" aria-hidden />
        merged
      </Badge>
    );
  }
  if (state === "closed") {
    return (
      <Badge
        variant="outline"
        className="shrink-0 border-surface-error-border text-[10px] text-surface-error-foreground"
      >
        <XCircle className="mr-0.5 size-3" aria-hidden />
        closed
      </Badge>
    );
  }
  return (
    <Badge
      variant="outline"
      className="shrink-0 border-surface-success-border text-[10px] text-surface-success-foreground"
    >
      <CheckCircle2 className="mr-0.5 size-3" aria-hidden />
      open
    </Badge>
  );
}

function RelatedPRsSkeleton() {
  return (
    <div className="mt-2 space-y-2" aria-hidden>
      {[0, 1, 2].map((i) => (
        <div key={i} className="rounded-md border bg-background px-3 py-2.5">
          <div className="h-3 w-3/4 animate-pulse rounded bg-muted" />
          <div className="mt-2 h-2 w-1/2 animate-pulse rounded bg-muted" />
        </div>
      ))}
    </div>
  );
}
