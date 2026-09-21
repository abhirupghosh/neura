"use client";

/**
 * `/transcripts/repo/[repo_key]`, flat list of telemetry sessions for
 * a single derived repo (NEURA-657). The sentinel `__none__` routes the
 * "unattributed" bucket here too.
 */

import Link from "next/link";
import { useParams } from "next/navigation";
import { useMemo } from "react";
import { ArrowLeft, Boxes, ExternalLink, MoreHorizontal } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { UNATTRIBUTED_REPO_KEY, useTelemetryRepos } from "@/lib/api/telemetry";

import { SessionsList } from "../../_components/sessions-list";

export default function RepoTranscriptsPage() {
  const params = useParams<{ repo_key: string }>();
  const rawRepoKey = params?.repo_key ?? "";
  // Next decodes route segments automatically, but we double-guard for
  // safety since callers may URL-encode "/" themselves.
  const repoKey = decodeURIComponent(rawRepoKey);
  const isUnattributed = repoKey === UNATTRIBUTED_REPO_KEY;

  // Reuse the (already-cached) repos rollup so we can surface the canonical
  // owner/repo identity in the header without adding a dedicated fetch. SWR
  // dedupes this against the landing page request that populated it.
  const { data: reposData } = useTelemetryRepos();
  const repo = reposData?.repos.find((r) => r.repo_key === repoKey);
  const isCanonical =
    !!repo && repo.matched && !repo.ambiguous && !!repo.repo_full_name;
  const canonicalName = isCanonical ? repo.repo_full_name : null;

  const displayLabel = isUnattributed
    ? "Unattributed"
    : (canonicalName ?? repoKey);
  const emptyBody = useMemo(
    () => (
      <div className="space-y-3">
        <p>
          Once your daemon ships events tagged with this repo, they will show up
          here.
        </p>
        <Button asChild variant="outline" size="sm">
          <Link href="/transcripts">
            <ArrowLeft className="mr-1 size-3.5" />
            Back to all repos
          </Link>
        </Button>
      </div>
    ),
    [],
  );

  return (
    <div className="flex h-full flex-col gap-4">
      <div>
        <nav className="mb-1 flex items-center gap-1.5 text-xs text-muted-foreground">
          <Link
            href="/transcripts"
            className="hover:text-foreground hover:underline underline-offset-4"
          >
            Transcripts
          </Link>
          <span aria-hidden>›</span>
          <span className="text-foreground truncate">{displayLabel}</span>
        </nav>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="truncate text-xl font-semibold">{displayLabel}</h1>
          {canonicalName ? (
            <a
              href={`https://github.com/${canonicalName}`}
              target="_blank"
              rel="noopener noreferrer"
              aria-label={`Open ${canonicalName} on GitHub`}
              className="inline-flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground active:scale-[0.96]"
              style={{
                transitionProperty: "background-color, color, transform",
                transitionDuration: "120ms",
              }}
            >
              <ExternalLink aria-hidden className="size-4" />
            </a>
          ) : !isUnattributed && repo ? (
            <Badge
              variant="outline"
              className="border-muted-foreground/30 text-[10px] font-medium uppercase tracking-wide text-muted-foreground"
              title={
                repo.ambiguous
                  ? "This key matched more than one repo."
                  : "We couldn't match this key to a known GitHub repo."
              }
            >
              {repo.ambiguous ? "ambiguous" : "unmatched"}
            </Badge>
          ) : null}
        </div>
        <p className="text-sm text-muted-foreground">
          {isUnattributed
            ? "Sessions where we couldn't identify the repo."
            : "Sessions in this repository, newest first."}
        </p>
        {!isUnattributed ? (
          <div className="mt-3 flex flex-wrap gap-2">
            {isCanonical && canonicalName ? (
              <Button asChild variant="outline" size="sm" className="h-8 gap-1.5">
                <Link
                  href={`/repos/${canonicalName.split("/").map(encodeURIComponent).join("/")}?tab=prs`}
                  data-testid="open-repo-hub"
                >
                  Pull requests
                </Link>
              </Button>
            ) : null}
            {/* The 3D file map is exploratory, so it lives one click deeper
                rather than competing with the primary action. */}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-8 w-8 p-0"
                  aria-label="More actions"
                >
                  <MoreHorizontal className="size-3.5" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start">
                <DropdownMenuItem asChild>
                  <Link
                    href={`/transcripts/repo/${encodeURIComponent(repoKey)}/graph`}
                    data-testid="open-repo-graph"
                  >
                    <Boxes className="size-3.5" />
                    3D file map (experimental)
                  </Link>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        ) : null}
      </div>
      <SessionsList
        repoKey={repoKey}
        emptyHeading="No sessions yet on this repo"
        emptyBody={emptyBody}
      />
    </div>
  );
}
