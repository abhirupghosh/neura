"use client";

/**
 * Hook that hydrates the "Related PRs" rail with PRs reverse-linked from each
 * Linear ticket attached to the current PR (NEURA-500 polish).
 *
 * Fan-out: one fetch per Linear identifier, results merged + deduped by
 * `${owner}/${repo}#${number}` and stripped of the current PR.
 *
 * Hook-count safety: we deliberately do NOT call `useSWR` inside a loop
 * (a Rules-of-Hooks regression caught in Phase 10 of NEURA-500 — the previous
 * `identifiers.map(id => useSWR(...))` shape blew up because the array
 * length flips from 0 -> N once the companion payload arrives). Instead
 * we mirror the pattern in `use-originating-pr-files.ts`:
 *   - imperatively call SWR's global `mutate(key, fetcher)` from an effect
 *   - store results in component state
 *   - keep the hook count constant across renders
 *
 * State-update discipline: the effect never calls `setState` synchronously
 * (would trip `react-hooks/set-state-in-effect`). The single resolved-state
 * setter fires from the settled `Promise.all` callback, and the empty-input
 * case short-circuits in the `useMemo` below without touching state.
 *
 * Loading flag: derived (NOT stored) — we know we're loading when the
 * `identifierKey` snapshot the last fetch resolved for no longer matches
 * the current one (i.e. inputs changed and the new fetch hasn't settled).
 *
 * SWR cache key shape: `["linear-prs", identifier, state]` — shared with
 * any future consumer (e.g. the Linear-ticket detail rail) so multiple
 * surfaces dedup the same fetch.
 */

import { useEffect, useMemo, useState } from "react";
import { useSWRConfig } from "swr";

import {
  fetchPRsForLinearIssue,
  isLinearIdentifier,
  mergeRelatedPRs,
  type LinearPRsResponse,
  type RelatedPR,
} from "@/lib/api/pr-diff";

export interface UseRelatedPRsArgs {
  /** Linear identifiers linked to the current PR (e.g. ["NEURA-500"]). */
  linearIdentifiers: ReadonlyArray<string>;
  /**
   * Stable per-PR key for the CURRENT PR, used to exclude self from results.
   * Must match the key shape produced by `relatedPRKey` —
   * `${owner.toLowerCase()}/${repo.toLowerCase()}#${pr_number}`.
   */
  currentPRKey: string;
  /** Defaults to "open" — matches the rail's "other open PRs" intent. */
  state?: "open" | "closed" | "merged" | "all";
}

export interface UseRelatedPRsResult {
  data: RelatedPR[] | undefined;
  isLoading: boolean;
  error: Error | null;
}

interface FetchSnapshot {
  /**
   * The `identifierKey` (joined identifier list) the resolved responses
   * correspond to. A mismatch with the current key means a fetch is in
   * flight (loading) and the stored responses are stale.
   */
  key: string;
  responsesByIdentifier: Map<string, LinearPRsResponse>;
  error: Error | null;
}

const EMPTY_SNAPSHOT: FetchSnapshot = {
  key: "",
  responsesByIdentifier: new Map(),
  error: null,
};

export function useRelatedPRs({
  linearIdentifiers,
  currentPRKey,
  state = "open",
}: UseRelatedPRsArgs): UseRelatedPRsResult {
  const { mutate } = useSWRConfig();

  // Stabilize the identifier list so we don't re-fire fetches every render
  // when the parent passes a fresh array reference for the same values.
  const validIdentifiers = useMemo(() => {
    const seen = new Set<string>();
    const out: string[] = [];
    for (const id of linearIdentifiers) {
      if (!isLinearIdentifier(id)) continue;
      if (seen.has(id)) continue;
      seen.add(id);
      out.push(id);
    }
    return out;
  }, [linearIdentifiers]);

  // Effect dep needs a primitive — the array reference flips even when
  // contents are stable. Join with a delimiter that can't appear in an
  // identifier to avoid false matches.
  const identifierKey = validIdentifiers.join("|");

  const [snapshot, setSnapshot] = useState<FetchSnapshot>(EMPTY_SNAPSHOT);

  useEffect(() => {
    // Empty-identifier case is handled in the `useMemo` below — no state
    // update needed here, which keeps `react-hooks/set-state-in-effect`
    // quiet (synchronous setState inside an effect body trips that rule).
    if (validIdentifiers.length === 0) return;

    let cancelled = false;
    Promise.all(
      validIdentifiers.map(async (identifier) => {
        const key = ["linear-prs", identifier, state] as const;
        try {
          // Reuse SWR cache via mutate(key, fetcher) — if another surface
          // already populated this key, SWR returns the cached value
          // without a fresh fetch. `revalidate: false` keeps the cached
          // value authoritative for this render cycle.
          const data = await mutate<LinearPRsResponse>(
            key,
            () => fetchPRsForLinearIssue(identifier, { state, limit: 20 }),
            { revalidate: false, populateCache: true },
          );
          return { identifier, data };
        } catch (err) {
          return { identifier, err: err as Error };
        }
      }),
    ).then((results) => {
      if (cancelled) return;
      const next = new Map<string, LinearPRsResponse>();
      let firstError: Error | null = null;
      for (const result of results) {
        if ("err" in result && result.err) {
          if (!firstError) firstError = result.err;
          continue;
        }
        if (result.data) next.set(result.identifier, result.data);
      }
      // Single setState from a settled Promise — not "synchronous inside
      // an effect body", so no rules-of-hooks-style cascade.
      setSnapshot({
        key: identifierKey,
        responsesByIdentifier: next,
        error: firstError,
      });
    });
    return () => {
      cancelled = true;
    };
    // `identifierKey` is a primitive snapshot of validIdentifiers' contents, so
    // the effect re-runs whenever they change. validIdentifiers itself is a
    // fresh reference every render (the upstream source rail is unmemoized), so
    // listing it would refetch on every render. Key on the primitive instead.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [identifierKey, state, mutate]);

  const isLoading =
    validIdentifiers.length > 0 && snapshot.key !== identifierKey;

  const merged = useMemo(() => {
    if (validIdentifiers.length === 0) return [];
    if (snapshot.key !== identifierKey) return [];
    const responses = validIdentifiers.map((id) =>
      snapshot.responsesByIdentifier.get(id),
    );
    return mergeRelatedPRs(responses, currentPRKey);
    // identifierKey keys validIdentifiers' contents (see effect above).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [identifierKey, snapshot, currentPRKey]);

  return {
    data: validIdentifiers.length === 0 ? [] : isLoading ? undefined : merged,
    isLoading,
    error: snapshot.key === identifierKey ? snapshot.error : null,
  };
}
