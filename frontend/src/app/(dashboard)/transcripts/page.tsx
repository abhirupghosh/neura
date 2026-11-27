"use client";

/**
 * `/transcripts` — the recent-sessions landing (Project 031, lane A).
 *
 * Reversed from the repo-grid it replaced: the first thing on screen is a
 * list of sessions, newest first, grouped by calendar day. Repos moved from a
 * grid of cards into one facet of the rail on the left, because a repo was
 * never the thing someone came here to find — a session was.
 *
 * Mine / Team (D2, 2026-10-03): transcripts are team-readable, so the page
 * reads either the caller's sessions or the whole team's, and the same scope
 * drives the search. Team is the default — the point is finding what anyone
 * on the team already did — and team rows carry their owner's name.
 *
 * The rail is rendered in every state and drives both modes: it filters the
 * list, and once the reader types it filters the full-text search, so
 * switching modes never reflows the page under the cursor.
 *
 * `/transcripts/all` keeps the table view; the header links to it as
 * "Open as table".
 */

import { useEffect, useState } from "react";
import Link from "next/link";

import { PageHeader } from "@/components/page-header";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { SearchField } from "@/components/ui/search-field";
import {
  useTelemetryRepos,
  useTelemetrySessionCount,
  useTelemetryTeam,
  type TranscriptScope,
} from "@/lib/api/telemetry";
import { cn } from "@/lib/utils";

import { FamilySearchResults, type FamilySearchFilters } from "./_components/family-search-results";
import {
  activeWindowDays,
  countActiveFacets,
  defaultSessionFacets,
  DEFAULT_SINCE_DAYS,
  isNarrowed,
  SessionFacets,
  type SessionFacetValue,
} from "./_components/session-facets";
import { SessionsList } from "./_components/sessions-list";
import { TranscriptsTabs } from "./_components/transcripts-tabs";

/** Pause in typing before a search request goes out. */
const SEARCH_DEBOUNCE_MS = 450;

export default function TranscriptsPage() {
  const [scope, setScope] = useState<TranscriptScope>("team");
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  // Seeded once, at mount: recomputing `since` every render would re-key the
  // sessions SWR fetch on every keystroke elsewhere on the page.
  const [facets, setFacets] = useState<SessionFacetValue>(() =>
    defaultSessionFacets(),
  );
  // A teammate filter means nothing under Mine; the rail hides it there, so
  // the queries must not carry it either. The repo rollup follows it too, so
  // the Repo facet counts the selected teammate's sessions.
  const userId = scope === "team" ? facets.userId : undefined;
  const { data, error, mutate } = useTelemetryRepos({ scope, userId });
  // The number beside "No captured parent" is the length of the list that
  // toggle opens: the orphans view under every other facet the reader set.
  const { data: orphanCount } = useTelemetrySessionCount({
    scope,
    userId,
    tool: facets.tool || undefined,
    repoKey: facets.repoKey,
    orphans: true,
    since: facets.since,
    hasErrors: facets.hasErrors,
    hasIssueRef: facets.hasIssueRef,
  });
  const {
    data: teamData,
    error: teamError,
    mutate: mutateTeam,
  } = useTelemetryTeam();

  useEffect(() => {
    // Long enough that type-ahead does not fire a corpus-wide ranking per
    // keystroke; the server holds only a few searches at once.
    const handle = window.setTimeout(
      () => setDebouncedQuery(query.trim()),
      SEARCH_DEBOUNCE_MS,
    );
    return () => window.clearTimeout(handle);
  }, [query]);

  // The landing's 30-day window is a list default, not a search default:
  // "has anyone done this before?" is an all-time question. Search honours a
  // window only once the reader has picked one, and the rail shows exactly
  // the window the search is using. `windowChoice` says which of the two the
  // current `facets.since` is: the page's own default, or the reader's pick.
  // Every path that resets the facets resets it too (`resetFacets`).
  const [windowChoice, setWindowChoice] = useState<"default" | "picked">("default");

  const searching = debouncedQuery.length >= 2;
  const railValue: SessionFacetValue =
    searching && windowChoice === "default" ? { ...facets, since: undefined } : facets;

  function handleFacetsChange(next: SessionFacetValue) {
    // The rail hands back `railValue` patched, so while searching with the
    // default window its `since` is the search's `undefined`. Only picking a
    // DIFFERENT window replaces the list's own default — compared as windows,
    // not as timestamps, since every click mints a fresh `since` and
    // re-clicking the active pill is not a choice. Any other facet change
    // keeps the window, or clearing the query would show all time.
    const picked = activeWindowDays(next.since) !== activeWindowDays(railValue.since);
    if (picked) setWindowChoice("picked");
    setFacets(picked ? next : { ...next, since: facets.since });
  }

  function resetFacets() {
    setFacets(defaultSessionFacets());
    setWindowChoice("default");
  }
  const repos = data?.repos ?? [];
  const rolloutPending = Boolean(error && error.status === 404);
  const reposFailed = Boolean(error && error.status !== 404);
  const narrowed = isNarrowed(facets);
  // The reader changed nothing and the page's own default window is the only
  // narrowing in play.
  const windowOnly =
    narrowed && Boolean(facets.since) && countActiveFacets(facets) === 0;
  const searchFilters: FamilySearchFilters = {
    scope,
    userId,
    repoKey: facets.repoKey,
    tool: facets.tool || undefined,
    speakers: facets.speaker ? [facets.speaker] : undefined,
    since: railValue.since,
    hasPr: facets.hasIssueRef,
  };

  function changeScope(next: TranscriptScope) {
    setScope(next);
    // The repo rollup and the teammate list are scope-specific. The window
    // is not, so it — and whether the reader picked it — carries over.
    setFacets((prev) => ({ ...prev, repoKey: undefined, userId: undefined }));
  }

  return (
    <div className="flex flex-col gap-6">
      {/* Header */}
      <PageHeader
        title="Sessions"
        className="border-foreground/70"
        descriptionClassName="text-foreground"
        description={
          scope === "team"
            ? "Coding sessions from everyone on the team — Claude Code, Codex, and Grok."
            : "Your recent coding sessions from Claude Code, Codex, and Grok."
        }
        actions={
          <Link
            href="/transcripts/all"
            className="inline-flex h-9 w-fit items-center self-start justify-center rounded-md border border-foreground/70 px-3 text-sm font-medium text-foreground"
          >
            Open as table
          </Link>
        }
        nav={<TranscriptsTabs />}
      />

      <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center" role="search">
        <ScopeToggle value={scope} onChange={changeScope} />
        <SearchField
          aria-label="Search sessions and messages…"
          placeholder={
            scope === "team" ? "Search the team's sessions…" : "Search your sessions…"
          }
          value={query}
          onValueChange={setQuery}
          data-testid="transcripts-message-search"
          variant="contrast"
          className="h-11 min-w-0 w-full sm:h-8 sm:flex-1"
          type="search"
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              setQuery("");
            }
          }}
        />
      </div>

      <div className="flex flex-col gap-4">
        <SessionFacets
          initiallyOpen={false}
          repos={repos}
          value={railValue}
          onChange={handleFacetsChange}
          mode={searching ? "search" : "list"}
          scope={scope}
          team={teamData?.members ?? []}
          // The repo rollup feeds one facet. Its failure degrades that facet
          // and nothing else — see the comment on the content column.
          reposError={reposFailed ? error!.message : null}
          reposRollout={rolloutPending}
          onRetryRepos={() => {
            void mutate();
          }}
          // A failed teammate lookup is a retryable notice in the Person
          // facet, never a one-person "Everyone" list.
          teamError={teamError ? teamError.message || "Failed to load teammates." : null}
          onRetryTeam={() => {
            void mutateTeam?.();
          }}
          orphanCount={orphanCount?.count ?? null}
        />
        <div className="flex flex-col gap-3">
          {/* The session list is the page. It has its own hook and its own
              error state, so a failed `/telemetry/repos` must not stand in
              front of it: the old code rendered "Failed to load repos" (or a
              rollout card) *instead of* the list, and a reader whose repo
              rollup 500'd saw an empty column while their sessions were
              sitting there, fetched and fine. */}
          {searching ? (
            <FamilySearchResults
              // Resets its own page accumulator whenever the request changes
              // (it keys its body on the first page's request).
              query={debouncedQuery}
              filters={searchFilters}
              narrowed={isNarrowed(railValue, "search")}
            />
          ) : (
            <SessionsList
              // Re-keyed on the facet set so the page accumulator resets when
              // the reader changes what they are asking for.
              key={`${scope}::${facetKey(facets)}`}
              scope={scope}
              userId={userId}
              tool={facets.tool ?? ""}
              repoKey={facets.repoKey}
              since={facets.since}
              hasErrors={facets.hasErrors}
              hasIssueRef={facets.hasIssueRef}
              orphans={facets.showOrphans}
              groupByDate
              emptyHeading={scope === "team" ? "No team sessions yet." : "No sessions yet."}
              // A narrowed list that comes back empty must never render the
              // install-the-daemon prompt, so the gate is `isNarrowed`, not
              // the `Filters (N)` count: the default 30-day window narrows
              // while counting zero, and "All" counts one while narrowing
              // nothing. `windowOnly` is the case that used to slip through —
              // the reader touched nothing and the default window is the only
              // thing hiding their sessions.
              renderEmpty={
                narrowed ? (
                  <FilteredEmptyState
                    windowOnly={windowOnly}
                    onClear={resetFacets}
                    onShowAllTime={() =>
                      setFacets((prev) => ({ ...prev, since: undefined }))
                    }
                  />
                ) : undefined
              }
            />
          )}
        </div>
      </div>
    </div>
  );
}

/** Identity of the facet set, for remounting the paginated list. */
function facetKey(facets: SessionFacetValue): string {
  return [
    facets.repoKey ?? "all",
    facets.tool || "all",
    facets.since ?? "all",
    facets.hasErrors ? "err" : "",
    facets.hasIssueRef ? "issue" : "",
    facets.showOrphans ? "orphans" : "",
    facets.userId ?? "anyone",
    facets.speaker || "any-speaker",
  ].join("::");
}

/**
 * Mine / Team. A segmented control rather than a facet: it changes what the
 * whole page is about — the list, the repo rollup and the search — not one
 * filter among many.
 */
function ScopeToggle({
  value,
  onChange,
}: {
  value: TranscriptScope;
  onChange: (next: TranscriptScope) => void;
}) {
  const options: ReadonlyArray<{ value: TranscriptScope; label: string }> = [
    { value: "mine", label: "Mine" },
    { value: "team", label: "Team" },
  ];
  return (
    <div
      role="radiogroup"
      aria-label="Whose sessions"
      className="inline-flex h-11 w-fit shrink-0 items-center self-start rounded-md border border-foreground/70 p-0.5 sm:h-8"
      data-testid="transcripts-scope"
    >
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          role="radio"
          aria-checked={value === option.value}
          onClick={() => onChange(option.value)}
          className={cn(
            "h-full rounded px-3 text-sm font-medium transition-colors",
            value === option.value
              ? "bg-foreground text-background"
              : "text-foreground hover:bg-accent",
          )}
          data-testid={`transcripts-scope-${option.value}`}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

/**
 * Shown when the list came back empty *and* the reader has narrowed it — the
 * install prompt would be a lie here, since the absence is the filters'
 * doing, not the daemon's.
 *
 * `windowOnly` is the case that used to fall through to the install prompt:
 * the reader touched nothing, the page's own default 30-day window is the
 * only thing suppressing rows, and the recovery is one click. Naming the
 * window and offering to drop it is the whole content of that state — "Clear
 * filters" would be a no-op, since the default *is* the filter.
 */
function FilteredEmptyState({
  windowOnly,
  onClear,
  onShowAllTime,
}: {
  windowOnly?: boolean;
  onClear: () => void;
  onShowAllTime: () => void;
}) {
  return (
    <EmptyState
      title={
        <span className="text-h3">
          {windowOnly
            ? `No sessions in the last ${DEFAULT_SINCE_DAYS} days.`
            : "Nothing matches these filters."}
        </span>
      }
      variant="contrast"
      className="w-full"
      data-testid="transcripts-filtered-empty"
      data-window-only={windowOnly ? "true" : undefined}
      action={
        windowOnly ? (
          <Button
            type="button"
            variant="outline-strong"
            size="sm"
            className="h-11 md:h-8"
            onClick={onShowAllTime}
            data-testid="transcripts-show-all-time"
          >
            Show all time
          </Button>
        ) : (
          <Button
            type="button"
            variant="outline-strong"
            size="sm"
            className="h-11 md:h-8"
            onClick={onClear}
            data-testid="transcripts-clear-filters"
          >
            Clear filters
          </Button>
        )
      }
    />
  );
}
