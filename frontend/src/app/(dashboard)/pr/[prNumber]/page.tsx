"use client";

/**
 * Legacy `/pr/[prNumber]` route — kept as a backwards-compat shim because
 * old GitHub PR comments link to it (the bot used to emit
 * `https://neura.abhirupghosh.com/pr/{number}` before the URL shape went
 * repo-aware in feat/repo-aware-pr-companion-urls).
 *
 * Behaviour:
 *  - look up the PR Companion payload via the legacy number-only API
 *    (which already emits a server-side `legacy_pr_lookup` warning log so
 *    we can audit how often this path is hit in production)
 *  - if the response carries a usable `repository` ("owner/repo"), redirect
 *    to the canonical `/pr/r/{owner}/{repo}/{prNumber}` URL
 *  - if lookup returns 404 → render a "Not found" view
 *  - if the response shape is unrecognisable → fall through to the regular
 *    PrCompanionPage shell rather than dead-ending the user
 */

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { PrCompanionPage } from "@/components/pr-companion/pr-companion-page";
import { getPrCompanion } from "@/lib/api";

type ResolutionState =
  | { status: "loading" }
  | { status: "redirecting"; target: string }
  | { status: "not-found" }
  | { status: "fallback" };

function parseRepository(repository: string | null | undefined): {
  owner: string;
  repo: string;
} | null {
  if (!repository) return null;
  const trimmed = repository.trim();
  if (!trimmed || !trimmed.includes("/")) return null;
  const [owner, repo] = trimmed.split("/", 2);
  if (!owner || !repo) return null;
  return { owner: owner.trim(), repo: repo.trim() };
}

export default function LegacyPrPage() {
  const { prNumber } = useParams<{ prNumber: string }>();
  const router = useRouter();
  const [state, setState] = useState<ResolutionState>({ status: "loading" });

  useEffect(() => {
    if (!prNumber) {
      // No prNumber → nothing to look up; the render branch below renders
      // the "not found" view directly without touching state.
      return;
    }
    let cancelled = false;
    (async () => {
      try {
        const companion = await getPrCompanion(prNumber);
        if (cancelled) return;
        const parsed = parseRepository(companion.repository);
        if (parsed) {
          const target = `/pr/r/${encodeURIComponent(parsed.owner)}/${encodeURIComponent(
            parsed.repo
          )}/${prNumber}`;
          // The backend resolved a single most-recent match across repos.
          // Warn so we can spot legacy-URL collisions when triaging
          // browser-side telemetry alongside the server-side
          // `legacy_pr_lookup` log.
          console.warn("pr_companion.legacy_url_redirect", {
            prNumber,
            target,
            repository: companion.repository,
          });
          setState({ status: "redirecting", target });
          router.replace(target);
          return;
        }
        // Backend served a payload but we can't infer the repo — render the
        // companion in-place via the legacy URL rather than break the link.
        setState({ status: "fallback" });
      } catch (err) {
        if (cancelled) return;
        const message = err instanceof Error ? err.message : String(err);
        if (message.includes("404") || message.toLowerCase().includes("not found")) {
          setState({ status: "not-found" });
          return;
        }
        setState({ status: "fallback" });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [prNumber, router]);

  // Missing prNumber is handled here (in render) rather than in the effect to
  // satisfy the react-hooks/set-state-in-effect rule — the route guarantees
  // prNumber is present, this branch only protects against the type system.
  const effectiveStatus: ResolutionState["status"] =
    !prNumber ? "not-found" : state.status;

  if (effectiveStatus === "loading" || effectiveStatus === "redirecting") {
    return (
      <div className="mx-auto flex w-full max-w-[1480px] flex-col gap-3 px-1 py-6 text-sm text-muted-foreground">
        <p>Looking up PR #{prNumber}...</p>
        {state.status === "redirecting" ? (
          <p>
            Redirecting to{" "}
            <Link href={state.target} className="font-medium text-primary hover:underline">
              {state.target}
            </Link>
          </p>
        ) : null}
      </div>
    );
  }

  if (effectiveStatus === "not-found") {
    return (
      <div className="mx-auto flex w-full max-w-[1480px] flex-col gap-3 px-1 py-6">
        <h1 className="text-lg font-semibold">PR Companion not found</h1>
        <p className="text-sm text-muted-foreground">
          No PR Companion is on file for PR #{prNumber}. This legacy URL is
          repo-agnostic, so if you have the same PR number across multiple
          repos, paste a repo-aware URL like{" "}
          <code className="rounded bg-muted px-1.5 py-0.5 text-xs">
            /pr/r/{`{owner}`}/{`{repo}`}/{prNumber}
          </code>
          .
        </p>
        <Link href="/projects" className="text-sm font-medium text-primary hover:underline">
          Back to projects
        </Link>
      </div>
    );
  }

  return <PrCompanionPage />;
}
