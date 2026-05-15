"use client";

/**
 * Hook that returns a Map<filename, parentPRNumber> for the originating-
 * PR badge (Phase 9 of NEURA-500).
 *
 * Pulls the current PR's stack and the file list of every parent PR
 * (via SWR — same cache key shape as the diff view so the requests
 * dedup across page navigation). Then runs the filename-level
 * attribution via `computeOriginatingPRFiles`.
 *
 * Gotcha: this hook calls `useSWR` inside a loop sized by
 * `stack.entries.length`. SWR's docs flag that calling hooks in a loop
 * is unsafe in general — but it's safe here because the loop length
 * (number of parent PRs) is stable for the lifetime of a single PR
 * page. Navigating to a sibling PR remounts this hook from scratch.
 *
 * Returns an empty map for lone PRs so consumers can use it
 * unconditionally without an outer branch.
 */

import { useMemo } from "react";
import useSWR from "swr";

import { fetchPRFiles, type PRFile } from "@/lib/api/pr-diff";
import { computeOriginatingPRFiles } from "@/lib/pr-stack";
import { useOptionalPRStack } from "./pr-stack-context";

export function useOriginatingPRFiles(): Map<string, number> {
  const ctx = useOptionalPRStack();
  const stack = ctx?.stack;
  const owner = ctx?.owner;
  const repo = ctx?.repo;
  // Memoize so the dep array of the final useMemo stays stable across
  // renders when the stack response is unchanged. Without this the
  // `entries` reference flips every render (new empty array via ??).
  const entries = useMemo(() => stack?.entries ?? [], [stack]);

  // We need a stable-length loop. The hook is remounted on PR
  // navigation, so this is fine in practice; ESLint's
  // react-hooks/rules-of-hooks won't catch a constant-length loop here,
  // but we keep the indirection minimal so future grep finds the
  // pattern.
  const parentFileResponses = entries.map((entry) =>
    // eslint-disable-next-line react-hooks/rules-of-hooks
    useSWR(
      owner && repo && !entry.is_current
        ? ["pr-files", owner, repo, entry.number]
        : null,
      () => fetchPRFiles(owner!, repo!, entry.number),
      { revalidateOnFocus: false }
    )
  );

  // The current PR's files are fetched by `PrDiffView` already. We
  // duplicate the SWR call here with the same key — SWR will return the
  // cached payload without hitting the network. If the diff view hasn't
  // mounted yet (e.g. checks panel rendered first), this triggers the
  // fetch; either way the cache stays warm.
  const currentEntry = entries.find((e) => e.is_current);
  const { data: currentData } = useSWR(
    owner && repo && currentEntry
      ? ["pr-files", owner, repo, currentEntry.number]
      : null,
    () => fetchPRFiles(owner!, repo!, currentEntry!.number),
    { revalidateOnFocus: false }
  );

  return useMemo(() => {
    if (!stack || stack.entries.length <= 1) return new Map<string, number>();
    const filesByPR = new Map<number, PRFile[]>();
    entries.forEach((entry, idx) => {
      if (entry.is_current) {
        if (currentData?.files) filesByPR.set(entry.number, currentData.files);
        return;
      }
      const resp = parentFileResponses[idx]?.data;
      if (resp?.files) filesByPR.set(entry.number, resp.files);
    });
    return computeOriginatingPRFiles(stack, filesByPR);
  }, [stack, entries, currentData, parentFileResponses]);
}
