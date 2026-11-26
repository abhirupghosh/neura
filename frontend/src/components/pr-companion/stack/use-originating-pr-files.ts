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

import { useEffect, useMemo, useState } from "react";
import useSWR, { useSWRConfig } from "swr";

import { fetchPRFiles, type PRFile } from "@/lib/api/pr-diff";
import { computeOriginatingPRFiles } from "@/lib/pr-stack";
import { useOptionalPRStack } from "./pr-stack-context";

export function useOriginatingPRFiles(): Map<string, number> {
  const ctx = useOptionalPRStack();
  const stack = ctx?.stack;
  const owner = ctx?.owner;
  const repo = ctx?.repo;
  const { mutate } = useSWRConfig();

  // Memoize so the dep array of the final useMemo stays stable across
  // renders when the stack response is unchanged. Without this the
  // `entries` reference flips every render (new empty array via ??).
  const entries = useMemo(() => stack?.entries ?? [], [stack]);

  // Fan-out file fetch for parent PRs WITHOUT calling useSWR in a loop.
  // The earlier `entries.map(() => useSWR(...))` shape violated the Rules
  // of Hooks because `entries.length` flips from 0 (pre-stack) → N
  // (post-stack), causing "Rendered more hooks than during the previous
  // render". We fetch imperatively here and store results in state so the
  // hook count is constant across renders.
  const [parentFilesByPR, setParentFilesByPR] = useState<Map<number, PRFile[]>>(
    () => new Map(),
  );
  useEffect(() => {
    if (!owner || !repo) return;
    let cancelled = false;
    const parents = entries.filter((e) => !e.is_current);
    if (parents.length === 0) return;
    Promise.all(
      parents.map(async (entry) => {
        // Reuse SWR cache via mutate(key, fetcher): if the diff view (or
        // a previous render) already populated this key, SWR returns the
        // cached value without a fresh fetch. We use the global `mutate`
        // because that's the documented surface for "fetch and update
        // the cache" outside a useSWR call site.
        const key = ["pr-files", owner, repo, entry.number] as const;
        try {
          const data = await mutate(key, () => fetchPRFiles(owner, repo, entry.number), {
            revalidate: false,
            populateCache: true,
          });
          return { number: entry.number, files: data?.files ?? [] };
        } catch {
          return { number: entry.number, files: [] };
        }
      }),
    ).then((results) => {
      if (cancelled) return;
      setParentFilesByPR((prev) => {
        const next = new Map(prev);
        for (const r of results) next.set(r.number, r.files);
        return next;
      });
    });
    return () => {
      cancelled = true;
    };
  }, [owner, repo, entries, mutate]);

  // The current PR's files are already fetched by `PrDiffView`. Subscribe
  // to the same SWR key so this hook re-renders when the data arrives.
  const currentEntry = entries.find((e) => e.is_current);
  const { data: currentData } = useSWR(
    owner && repo && currentEntry
      ? ["pr-files", owner, repo, currentEntry.number]
      : null,
    () => fetchPRFiles(owner!, repo!, currentEntry!.number),
    { revalidateOnFocus: false },
  );

  return useMemo(() => {
    if (!stack?.entries || stack.entries.length <= 1) return new Map<string, number>();
    const filesByPR = new Map<number, PRFile[]>();
    entries.forEach((entry) => {
      if (entry.is_current) {
        if (currentData?.files) filesByPR.set(entry.number, currentData.files);
        return;
      }
      const cached = parentFilesByPR.get(entry.number);
      if (cached) filesByPR.set(entry.number, cached);
    });
    return computeOriginatingPRFiles(stack, filesByPR);
  }, [stack, entries, currentData, parentFilesByPR]);
}
