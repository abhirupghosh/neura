"use client";

/**
 * Code: the existing diff viewer in review mode (findings inline under their
 * lines, finding badges in the tree, file filter, file N of M, Reviewed marks).
 */
import { useCallback, useMemo } from "react";
import dynamic from "next/dynamic";

import type { ReviewPanelResponse } from "@/lib/api/reviews";
import { reviewedFilesKey } from "@/lib/reviews/reviewed-files";
import { isUnresolved } from "@/lib/reviews/verdict";
import { PrDiffLoading } from "@/components/pr-companion/diff/pr-diff-loading";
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

  const findings = useMemo<DiffReviewFinding[]>(
    () =>
      open.map((f) => ({
        id: f.id,
        path: f.path,
        side: f.side === "LEFT" ? "LEFT" : "RIGHT",
        line: f.end_line ?? f.start_line,
        severity: f.severity,
      })),
    [open]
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

  const review = useMemo<DiffReviewOptions>(
    () => ({
      findings,
      renderFinding,
      hiddenThreadRootIds,
      reviewedKey: reviewedFilesKey(panel.repo, prNumber, panel.run?.head_sha ?? null),
      focus,
    }),
    [findings, renderFinding, hiddenThreadRootIds, panel.repo, prNumber, panel.run?.head_sha, focus]
  );

  return <PrDiffView owner={owner} repo={repo} prNumber={prNumber} review={review} />;
}
