"use client";

/**
 * Data and URL state shared by the Reviews inbox and the PR review view.
 *
 * Filters live in the URL (`?q=author:dev severity:P1&state=closed`) so the
 * PR view's queue shows the same PRs as the inbox it was opened from.
 */
import { useCallback, useMemo } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import useSWR from "swr";

import {
  fetchReviewInbox,
  fetchReviewPanel,
  fetchReviewPrSessions,
  type ReviewInboxParams,
  type ReviewInboxResponse,
  type ReviewPanelResponse,
  type ReviewPrSessionsResponse,
} from "@/lib/api/reviews";
import {
  formatToken,
  parseFilterQuery,
  paramsMatchNothing,
  tokensToParams,
  type FilterToken,
  type InboxState,
} from "@/lib/reviews/filters";
import { LIVE_REFRESH_MS } from "@/components/pr-companion/review/review-format";
import { usePanelRefresh } from "@/components/pr-companion/review/use-panel-refresh";

const INBOX_REFRESH_MS = 30_000;

export function parseState(value: string | null): InboxState {
  return value === "closed" || value === "all" ? value : "open";
}

export function useInboxQuery() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const q = params.get("q") ?? "";
  const state = parseState(params.get("state"));
  const tokens = useMemo(() => parseFilterQuery(q).tokens, [q]);

  const write = useCallback(
    (next: { tokens?: FilterToken[]; state?: InboxState }) => {
      const sp = new URLSearchParams(params.toString());
      const t = next.tokens ?? tokens;
      const s = next.state ?? state;
      const qs = t.map(formatToken).join(" ");
      if (qs) sp.set("q", qs);
      else sp.delete("q");
      if (s === "open") sp.delete("state");
      else sp.set("state", s);
      const str = sp.toString();
      router.replace(`${pathname}${str ? `?${str}` : ""}`, { scroll: false });
    },
    [params, pathname, router, state, tokens]
  );

  /** `?q=...&state=...` to carry the filters onto another Reviews URL. */
  const carry = useMemo(() => {
    const sp = new URLSearchParams();
    if (q) sp.set("q", q);
    if (state !== "open") sp.set("state", state);
    const str = sp.toString();
    return str ? `?${str}` : "";
  }, [q, state]);

  return {
    tokens,
    state,
    setTokens: (t: FilterToken[]) => write({ tokens: t }),
    setState: (s: InboxState) => write({ state: s }),
    /** One URL write for tokens and state together (two writes in one tick would race). */
    setFilters: (next: { tokens?: FilterToken[]; state?: InboxState }) => write(next),
    carry,
  };
}

/** How often the inbox refetches. An empty payload has no `items` array. */
export function inboxRefreshInterval(
  latest: { items?: { job_active?: boolean; run_status?: string | null }[] } | undefined,
): number {
  const live = latest?.items?.some(
    (item) => item.job_active || item.run_status === "queued" || item.run_status === "running",
  );
  return live ? LIVE_REFRESH_MS : INBOX_REFRESH_MS;
}

export function useReviewInbox(params: ReviewInboxParams | null) {
  const skip = params == null || paramsMatchNothing(params);
  const key = skip ? null : (["review-inbox", JSON.stringify(params)] as const);
  const res = useSWR<ReviewInboxResponse>(key, () => fetchReviewInbox(params ?? {}), {
    keepPreviousData: true,
    refreshInterval: inboxRefreshInterval,
  });
  // A filter that can match nothing (e.g. confidence>5) shows an empty list,
  // not the previous rows `keepPreviousData` would hold.
  if (params != null && skip) {
    return {
      ...res,
      data: { items: [], total: 0, limit: params.limit ?? 50, offset: 0 } as ReviewInboxResponse,
      error: undefined,
      isLoading: false,
    };
  }
  return res;
}

export function inboxParams(tokens: FilterToken[], state: InboxState, extra: Partial<ReviewInboxParams> = {}) {
  return { ...tokensToParams(tokens, state), ...extra };
}

export function useReviewPrSessions(
  prs: { repo: string; pr_number: number }[],
  perPr = 8,
) {
  const key = prs.length
    ? (["review-pr-sessions", perPr, prs.map((p) => `${p.repo}#${p.pr_number}`).join("\n")] as const)
    : null;
  return useSWR<ReviewPrSessionsResponse>(key, () => fetchReviewPrSessions(prs, perPr));
}

export function useReviewPanel(owner: string, repo: string, prNumber: number) {
  // Bounded short polls while the server backfills a reviewed PR's metadata.
  const refresh = usePanelRefresh();
  return useSWR<ReviewPanelResponse>(
    ["review-panel", owner, repo, prNumber],
    () => fetchReviewPanel(owner, repo, prNumber),
    refresh
  );
}

export function prHref(item: { repo: string; pr_number: number }, carry = ""): string {
  const [owner, name] = item.repo.split("/");
  return `/reviews/${encodeURIComponent(owner)}/${encodeURIComponent(name)}/${item.pr_number}${carry}`;
}
