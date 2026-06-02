"use client";

/**
 * `/transcripts/repo/[repo_key]`, flat list of telemetry sessions for
 * a single derived repo (NEURA-657). The sentinel `__none__` routes the
 * "unattributed" bucket here too.
 */

import Link from "next/link";
import { useParams } from "next/navigation";
import { useMemo } from "react";
import { ArrowLeft } from "lucide-react";

import { Button } from "@/components/ui/button";
import { UNATTRIBUTED_REPO_KEY } from "@/lib/api/telemetry";

import { SessionsList } from "../../_components/sessions-list";

export default function RepoTranscriptsPage() {
  const params = useParams<{ repo_key: string }>();
  const rawRepoKey = params?.repo_key ?? "";
  // Next decodes route segments automatically, but we double-guard for
  // safety since callers may URL-encode "/" themselves.
  const repoKey = decodeURIComponent(rawRepoKey);
  const isUnattributed = repoKey === UNATTRIBUTED_REPO_KEY;
  const displayLabel = isUnattributed ? "Unattributed" : repoKey;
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
        <h1 className="truncate text-xl font-semibold">{displayLabel}</h1>
        <p className="text-sm text-muted-foreground">
          {isUnattributed
            ? "Sessions where we couldn't identify the repo."
            : "Telemetry sessions for this repo, newest first."}
        </p>
      </div>
      <SessionsList
        repoKey={repoKey}
        emptyHeading="No sessions yet on this repo"
        emptyBody={emptyBody}
      />
    </div>
  );
}
