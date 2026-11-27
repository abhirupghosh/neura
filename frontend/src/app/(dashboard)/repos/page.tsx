"use client";

import { Suspense, useCallback, useMemo, useReducer, useRef } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import useSWR from "swr";
import { cn } from "@/lib/utils";
import { listAllPRs, listRepos } from "@/lib/api/github";
import type { GitHubPRSummary, RepoSummary } from "@/lib/types";
import { RepoFilterSelect } from "@/components/github/repo-filter-select";
import { RepoPRList } from "@/components/github/repo-pr-list";
import { PageHeader } from "@/components/page-header";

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

interface PullRequestPageState {
  key: string;
  extraPrs: GitHubPRSummary[];
  nextCursor: string | null;
  loadingMore: boolean;
  error: string | null;
  hasLoadedExtraPage: boolean;
}

type PullRequestPageAction =
  | { type: "load-more"; key: string }
  | {
      type: "append";
      key: string;
      prs: GitHubPRSummary[];
      nextCursor: string | null;
    }
  | { type: "error"; key: string; message: string };

function initialPullRequestPageState(key: string): PullRequestPageState {
  return {
    key,
    extraPrs: [],
    nextCursor: null,
    loadingMore: false,
    error: null,
    hasLoadedExtraPage: false,
  };
}

function activePullRequestPageState(
  state: PullRequestPageState,
  key: string,
): PullRequestPageState {
  return state.key === key ? state : initialPullRequestPageState(key);
}

function pullRequestPageReducer(
  state: PullRequestPageState,
  action: PullRequestPageAction,
): PullRequestPageState {
  const current = activePullRequestPageState(state, action.key);
  switch (action.type) {
    case "load-more":
      return { ...current, loadingMore: true, error: null };
    case "append":
      return {
        ...current,
        extraPrs: [...current.extraPrs, ...action.prs],
        nextCursor: action.nextCursor,
        loadingMore: false,
        hasLoadedExtraPage: true,
      };
    case "error":
      return { ...current, loadingMore: false, error: action.message };
  }
}

function ReposPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const authorInputRef = useRef<HTMLInputElement>(null);
  const [pageState, dispatchPageState] = useReducer(
    pullRequestPageReducer,
    "",
    initialPullRequestPageState,
  );

  const stateFilter = parseState(searchParams.get("state"));
  const repoFilter = searchParams.get("repo");
  const authorFilter = searchParams.get("author") ?? "";
  const filterKey = `${stateFilter}:${repoFilter ?? ""}:${authorFilter}`;

  // Friendly empty-state message reflecting the active filters, e.g.
  // "No open PRs in abhirupghosh/neura".
  const stateWord = stateFilter === "all" ? "" : `${stateFilter} `;
  const repoScope = repoFilter ? ` in ${repoFilter}` : " across all repositories";
  const authorScope = authorFilter ? ` by ${authorFilter}` : "";
  const emptyLabel = `No ${stateWord}PRs${repoScope}${authorScope}`;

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
  const {
    data: firstPage,
    error: firstPageError,
    isLoading,
    mutate,
  } = useSWR(
    ["prs", stateFilter, repoFilter, authorFilter],
    () =>
      listAllPRs({
        state: stateFilter,
        repo: repoFilter ?? undefined,
        author: authorFilter || undefined,
        limit: PAGE_LIMIT,
        view: "summary",
      }),
  );
  const activePageState = activePullRequestPageState(pageState, filterKey);
  const prs = useMemo(
    () => [...(firstPage?.prs ?? []), ...activePageState.extraPrs],
    [activePageState.extraPrs, firstPage?.prs],
  );
  const cursor = activePageState.hasLoadedExtraPage
    ? activePageState.nextCursor
    : firstPage?.next_cursor ?? null;
  const prError =
    firstPageError instanceof Error
      ? firstPageError.message
      : activePageState.error;

  const loadMore = useCallback(() => {
    if (!cursor || activePageState.loadingMore) return;
    dispatchPageState({ type: "load-more", key: filterKey });
    listAllPRs({
      state: stateFilter,
      repo: repoFilter ?? undefined,
      author: authorFilter || undefined,
      cursor,
      limit: PAGE_LIMIT,
      view: "summary",
    })
      .then((res) => {
        dispatchPageState({
          type: "append",
          key: filterKey,
          prs: res.prs,
          nextCursor: res.next_cursor,
        });
      })
      .catch((err) => {
        dispatchPageState({
          type: "error",
          key: filterKey,
          message: err instanceof Error ? err.message : "Failed to load PRs",
        });
      });
  }, [
    activePageState.loadingMore,
    authorFilter,
    cursor,
    filterKey,
    repoFilter,
    stateFilter,
  ]);

  return (
    <div className="mx-auto w-full max-w-[1280px] space-y-6">
      <PageHeader
        title="Repositories"
        description="Pull requests across linked repos. Open a repository for its transcripts and graph."
      />
      {repoFilter ? (
        <p>
          <a
            href={`/repos/${repoFilter.split("/").map(encodeURIComponent).join("/")}`}
            className="text-body-sm text-text-link underline-offset-4 hover:underline"
          >
            Open {repoFilter}
          </a>
        </p>
      ) : null}

      {/*
        Filter controls. Stack vertically on mobile (no horizontal scroll at
        320px) and flow into a single row from `sm` upward. The repo combobox
        replaces the old horizontally-scrolling chip strip.
      */}
      <div className="flex flex-col gap-3">
        {/* Repo combobox */}
        {reposError ? (
          <div className="rounded-md border border-surface-error-border bg-surface-error px-3 py-2 text-sm text-surface-error-foreground">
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
            className="inline-flex w-full overflow-hidden rounded-md border border-foreground/70 bg-background p-0.5 sm:w-auto"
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
                      ? "bg-foreground text-background"
                      : "text-foreground/80 hover:bg-accent hover:text-foreground"
                  )}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>

          {authorFilter || (!isLoading && prs.length > 0) ? (
          <div
            className="flex flex-1 items-center gap-2"
          >
            <input
              key={authorFilter}
              ref={authorInputRef}
              type="text"
              aria-label="Filter by author login"
              placeholder="Filter by author login…"
              defaultValue={authorFilter}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  updateQuery({ author: event.currentTarget.value || null });
                }
              }}
              className="h-10 min-w-0 flex-1 rounded-md border border-foreground/70 bg-background px-3 text-sm placeholder:text-foreground/70"
            />
            <button
              type="button"
              onClick={() =>
                updateQuery({ author: authorInputRef.current?.value || null })
              }
              className="inline-flex h-10 shrink-0 items-center rounded-md border border-foreground/70 px-3 text-sm font-medium text-foreground hover:bg-accent"
            >
              Apply
            </button>
            {authorFilter && (
              <button
                type="button"
                onClick={() => {
                  if (authorInputRef.current) authorInputRef.current.value = "";
                  updateQuery({ author: null });
                }}
                className="shrink-0 text-xs text-muted-foreground underline-offset-2 hover:underline"
              >
                Clear
              </button>
            )}
          </div>
          ) : null}
        </div>
      </div>

      <RepoPRList
        prs={prs}
        loading={isLoading}
        loadingMore={activePageState.loadingMore}
        hasMore={!!cursor}
        onLoadMore={loadMore}
        error={prError}
        onRetry={() => void mutate()}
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
