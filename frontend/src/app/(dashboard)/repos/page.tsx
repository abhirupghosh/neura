"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import useSWR from "swr";
import { cn } from "@/lib/utils";
import { listAllPRs, listRepos } from "@/lib/api/github";
import type { GitHubPR, RepoSummary } from "@/lib/types";
import { RepoFilterSelect } from "@/components/github/repo-filter-select";
import { RepoPRList } from "@/components/github/repo-pr-list";

type StateFilter = "open" | "closed" | "merged" | "all";
const STATE_TABS: { value: StateFilter; label: string }[] = [
  { value: "open", label: "Open" },
  { value: "closed", label: "Closed" },
  { value: "merged", label: "Merged" },
  { value: "all", label: "All" },
];

const PAGE_LIMIT = 20;

function parseState(raw: string | null): StateFilter {
  if (raw === "closed" || raw === "merged" || raw === "all") return raw;
  return "open";
}

function ReposPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const stateFilter = parseState(searchParams.get("state"));
  const repoFilter = searchParams.get("repo");
  const authorFilter = searchParams.get("author") ?? "";

  // Friendly empty-state message reflecting the active filters, e.g.
  // "No open PRs in abhirupghosh/neura".
  const stateWord = stateFilter === "all" ? "" : `${stateFilter} `;
  const repoScope = repoFilter ? ` in ${repoFilter}` : " across all repositories";
  const authorScope = authorFilter ? ` by ${authorFilter}` : "";
  const emptyLabel = `No ${stateWord}PRs${repoScope}${authorScope}`;

  // Local input mirror so typing doesn't hammer router pushes.
  const [authorInput, setAuthorInput] = useState(authorFilter);
  useEffect(() => {
    setAuthorInput(authorFilter);
  }, [authorFilter]);

  const updateQuery = useCallback(
    (patch: Record<string, string | null>) => {
      const next = new URLSearchParams(searchParams.toString());
      for (const [k, v] of Object.entries(patch)) {
        if (v === null || v === "") next.delete(k);
        else next.set(k, v);
      }
      const qs = next.toString();
      router.replace(qs ? `/repos?${qs}` : "/repos", { scroll: false });
    },
    [router, searchParams]
  );

  // ---- Repos (for chips) --------------------------------------------------
  const { data: repos, error: reposError } = useSWR<RepoSummary[]>(
    "repos",
    listRepos
  );

  // ---- PR list (paginated) ------------------------------------------------
  const [prs, setPrs] = useState<GitHubPR[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [prError, setPrError] = useState<string | null>(null);

  const fetchFirstPage = useCallback(() => {
    setLoading(true);
    setPrError(null);
    listAllPRs({
      state: stateFilter,
      repo: repoFilter ?? undefined,
      author: authorFilter || undefined,
      limit: PAGE_LIMIT,
    })
      .then((res) => {
        setPrs(res.prs);
        setCursor(res.next_cursor);
        setHasMore(!!res.next_cursor);
      })
      .catch((err) => {
        setPrError(err instanceof Error ? err.message : "Failed to load PRs");
        setPrs([]);
        setCursor(null);
        setHasMore(false);
      })
      .finally(() => setLoading(false));
  }, [stateFilter, repoFilter, authorFilter]);

  useEffect(() => {
    fetchFirstPage();
  }, [fetchFirstPage]);

  const loadMore = useCallback(() => {
    if (!cursor || loadingMore) return;
    setLoadingMore(true);
    listAllPRs({
      state: stateFilter,
      repo: repoFilter ?? undefined,
      author: authorFilter || undefined,
      cursor,
      limit: PAGE_LIMIT,
    })
      .then((res) => {
        setPrs((prev) => [...prev, ...res.prs]);
        setCursor(res.next_cursor);
        setHasMore(!!res.next_cursor);
      })
      .catch((err) => {
        setPrError(err instanceof Error ? err.message : "Failed to load PRs");
      })
      .finally(() => setLoadingMore(false));
  }, [cursor, loadingMore, stateFilter, repoFilter, authorFilter]);

  return (
    <div className="mx-auto w-full max-w-6xl space-y-6 p-6">
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold tracking-tight">Repositories</h1>
        <p className="text-sm text-muted-foreground">
          PRs across all linked repos.
        </p>
      </header>

      {/*
        Filter controls. Stack vertically on mobile (no horizontal scroll at
        320px) and flow into a single row from `sm` upward. The repo combobox
        replaces the old horizontally-scrolling chip strip.
      */}
      <div className="flex flex-col gap-3">
        {/* Repo combobox */}
        {reposError ? (
          <div className="rounded-md border border-red-500/30 bg-red-500/5 px-3 py-2 text-sm text-red-600">
            Failed to load repos.
          </div>
        ) : repos ? (
          <RepoFilterSelect
            repos={repos}
            selected={repoFilter}
            onSelect={(repo) => updateQuery({ repo })}
          />
        ) : (
          <div className="h-10 animate-pulse rounded-md bg-muted/40" />
        )}

        {/* State filter + author search */}
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <div
            role="tablist"
            aria-label="PR state"
            className="inline-flex w-full overflow-hidden rounded-md border bg-background p-0.5 sm:w-auto"
          >
            {STATE_TABS.map((tab) => {
              const active = stateFilter === tab.value;
              return (
                <button
                  key={tab.value}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() =>
                    updateQuery({
                      state: tab.value === "open" ? null : tab.value,
                    })
                  }
                  className={cn(
                    "feel-press flex-1 rounded px-2 py-1.5 text-center text-sm font-medium whitespace-nowrap transition-colors duration-150 ease-out sm:flex-none sm:px-3",
                    active
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:bg-accent hover:text-foreground"
                  )}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>

          <form
            className="flex flex-1 items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              updateQuery({ author: authorInput || null });
            }}
          >
            <input
              type="text"
              placeholder="Filter by author login…"
              value={authorInput}
              onChange={(e) => setAuthorInput(e.target.value)}
              className="h-10 min-w-0 flex-1 rounded-md border bg-background px-3 text-sm"
            />
            {authorFilter && (
              <button
                type="button"
                onClick={() => {
                  setAuthorInput("");
                  updateQuery({ author: null });
                }}
                className="shrink-0 text-xs text-muted-foreground underline-offset-2 hover:underline"
              >
                Clear
              </button>
            )}
          </form>
        </div>
      </div>

      <RepoPRList
        prs={prs}
        loading={loading}
        loadingMore={loadingMore}
        hasMore={hasMore}
        onLoadMore={loadMore}
        error={prError}
        onRetry={fetchFirstPage}
        emptyLabel={emptyLabel}
      />
    </div>
  );
}

/**
 * Next 16 requires `useSearchParams` consumers to be wrapped in `<Suspense>`
 * so the page can be statically prepared. The pattern mirrors
 * `(dashboard)/design-system/tokens/page.tsx`.
 */
export default function ReposPage() {
  return (
    <Suspense
      fallback={
        <div className="p-8 text-sm text-muted-foreground">Loading repos…</div>
      }
    >
      <ReposPageInner />
    </Suspense>
  );
}
