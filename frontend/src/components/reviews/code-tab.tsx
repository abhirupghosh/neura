"use client";

/**
 * Code: the existing diff viewer in review mode (findings inline under their
 * lines, finding badges in the tree, file filter, file N of M, Reviewed marks).
 */
import { useCallback, useMemo } from "react";
import dynamic from "next/dynamic";

import type { ReviewPanelResponse } from "@/lib/api/reviews";
import { reviewedFilesKey } from "@/lib/reviews/reviewed-files";
import { headMoved, isUnresolved } from "@/lib/reviews/verdict";
import { PrDiffLoading } from "@/components/pr-companion/diff/pr-diff-loading";
import { PRStackProvider } from "@/components/pr-companion/stack/pr-stack-context";
import type {
  DiffReviewFinding,
  DiffReviewOptions,
} from "@/components/pr-companion/diff/pr-diff-view";

import { InlineFindingCard } from "./finding-report";

const PrDiffView = dynamic(
  () => import("@/components/pr-companion/diff/pr-diff-view").then((mod) => mod.PrDiffView),
  { ssr: false, loading: () => <PrDiffLoading /> }
);

/** The inline comment id in a finding's `github_comment_url` (`#discussion_r123`). */
export function commentIdFromUrl(url: string | null | undefined): number | null {
  const m = url ? /#discussion_r(\d+)$/.exec(url) : null;
  return m ? Number(m[1]) : null;
}

/**
 * The findings the diff shows: the unresolved ones, plus the one "View in
 * diff" asked for when it is resolved (else the link would land on nothing).
 */
export function diffFindings<F extends ReviewPanelResponse["findings"][number]>(
  findings: readonly F[],
  focusFindingId: string | null
): F[] {
  const open = findings.filter(isUnresolved);
  const extra = focusFindingId ? findings.find((f) => f.id === focusFindingId) : undefined;
  return extra && !isUnresolved(extra) ? [...open, extra] : open;
}

export function CodeTab({
  owner,
  repo,
  prNumber,
  panel,
  focusFindingId,
}: {
  owner: string;
  repo: string;
  prNumber: number;
  panel: ReviewPanelResponse;
  focusFindingId: string | null;
}) {
  const pr = useMemo(() => ({ repo: panel.repo, number: prNumber }), [panel.repo, prNumber]);
  const open = useMemo(() => panel.findings.filter(isUnresolved), [panel.findings]);
  const byId = useMemo(() => new Map(panel.findings.map((f) => [f.id, f])), [panel.findings]);

  const shown = useMemo(
    () => diffFindings(panel.findings, focusFindingId),
    [panel.findings, focusFindingId]
  );
  const findings = useMemo<DiffReviewFinding[]>(
    () =>
      shown.map((f) => ({
        id: f.id,
        path: f.path,
        side: f.side === "LEFT" ? "LEFT" : "RIGHT",
        line: f.end_line ?? f.start_line,
        severity: f.severity,
        // A finding carried over from an older head keeps that head's lines.
        anchorSha: f.anchor_head_sha ?? null,
      })),
    [shown]
  );
  // A finding shown inline replaces its own posted GitHub comment thread.
  const hiddenThreadRootIds = useMemo(
    () =>
      new Set(
        open.flatMap((f) => {
          const id = commentIdFromUrl(f.github_comment_url);
          return id == null ? [] : [id];
        })
      ),
    [open]
  );
  const renderFinding = useCallback(
    (id: string) => {
      const finding = byId.get(id);
      return finding ? <InlineFindingCard finding={finding} pr={pr} /> : null;
    },
    [byId, pr]
  );
  const focused = focusFindingId ? byId.get(focusFindingId) : undefined;
  const focus = useMemo(
    () => (focused ? { path: focused.path, findingId: focused.id } : null),
    [focused]
  );

  // The diff always shows the PR's current head. When that moved past the
  // reviewed commit, the findings' line numbers belong to another file version.
  const runHead = panel.run?.head_sha ?? null;
  const prHead = panel.pr?.head_sha ?? null;
  const stale = headMoved({ runHeadSha: runHead, prHeadSha: prHead });
  const review = useMemo<DiffReviewOptions>(
    () => ({
      findings,
      renderFinding,
      hiddenThreadRootIds,
      // Marks belong to the diff on screen, so a new push starts clean.
      reviewedKey: (diffHead: string | null) =>
        reviewedFilesKey(panel.repo, prNumber, diffHead ?? prHead ?? runHead),
      expectedHeadSha: prHead,
      focus,
      anchorFindings: !stale,
    }),
    [findings, renderFinding, hiddenThreadRootIds, panel.repo, prNumber, prHead, runHead, focus, stale]
  );

  return (
    <div className="space-y-3">
      {stale ? (
        <p
          className="rounded-md border border-surface-warning-border bg-surface-warning px-3 py-2 text-sm text-surface-warning-foreground"
          data-testid="review-code-stale"
        >
          The review ran on {runHead!.slice(0, 7)}; this diff is the current head {prHead!.slice(0, 7)}.
          Findings are listed under their files instead of on line numbers.
        </p>
      ) : null}
      {/* The diff's stack nav bar and "from #N" pills read the PR stack context. */}
      <PRStackProvider owner={owner} repo={repo} number={prNumber}>
        <PrDiffView owner={owner} repo={repo} prNumber={prNumber} review={review} />
      </PRStackProvider>
    </div>
  );
}
