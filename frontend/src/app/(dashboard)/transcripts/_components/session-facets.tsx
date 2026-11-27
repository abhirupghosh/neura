"use client";

/**
 * Facet rail for the `/transcripts` recent-sessions list.
 *
 * Deliberately *pure*: props in, one `onChange` out, and no data hooks — the
 * repo rows and team members arrive from the caller's hooks. That is what
 * lets the fixture page mount this rail against synthetic data through the
 * exact production markup.
 *
 * One rail drives both modes of the page. In `list` mode every facet filters
 * the session list; in `search` mode the same values filter the full-text
 * search (repo, person, tool, date, linked PR), a Speaker facet appears, and
 * the two list-only signals stay visible but inert so the rail never reflows
 * under the reader's cursor when they start typing.
 *
 * Person follows the page's Mine / Team scope: under Mine it is a locked
 * "You" chip (there is nothing to choose, and hiding it would hide the
 * scope); under Team it lists every teammate (transcripts are team-readable,
 * D2).
 *
 * The rail sticks in the page scrollport, and each long list scrolls inside
 * its own group. A repo list of a few dozen names must not push Person, Tool,
 * and Date off the screen, and scrolling the session list must not take the
 * filters with it.
 */

import { useEffect, useRef, useState } from "react";
import { ChevronRight, FolderGit2, Lock, SlidersHorizontal } from "lucide-react";

import {
  UNATTRIBUTED_REPO_KEY,
  type TelemetryRepo,
  type TelemetryTeamMember,
  type TelemetryTextSpeaker,
  type TelemetryTool,
  type TranscriptScope,
} from "@/lib/api/telemetry";
import { SearchField } from "@/components/ui/search-field";
import { cn } from "@/lib/utils";

import { SPEAKER_LABELS, SPEAKER_TITLES, SPEAKERS } from "./speaker-labels";

// ---------------------------------------------------------------------------
// Value shape + defaults
// ---------------------------------------------------------------------------

export interface SessionFacetValue {
  /** Derived repo key, or {@link UNATTRIBUTED_REPO_KEY}. Undefined = all. */
  repoKey?: string;
  /** `""` means "All tools" — mirrors the list's own filter encoding. */
  tool?: TelemetryTool | "";
  /** ISO instant handed straight to `useTelemetrySessions`. */
  since?: string;
  hasErrors: boolean;
  /** Issue/PR reference on the list; a linked PR in search (`has_pr`). */
  hasIssueRef: boolean;
  /**
   * List the agent runs whose launcher was never captured (`orphans`) instead
   * of the sessions people started. Every other agent run lives on its
   * parent's page and is never a row here.
   */
  showOrphans: boolean;
  /** Teammate filter under Team scope. Undefined = everyone. */
  userId?: string;
  /** Search-only: who spoke the matching text. `""` = any speaker. */
  speaker?: TelemetryTextSpeaker | "";
}

/** Landing-page default window. Other surfaces keep their own. */
export const DEFAULT_SINCE_DAYS = 30;

const DATE_WINDOWS: ReadonlyArray<{ label: string; days: number | null }> = [
  { label: "Last 24h", days: 1 },
  { label: "7d", days: 7 },
  { label: "30d", days: 30 },
  { label: "All", days: null },
] as const;

/**
 * The Date facet, on the phone and in the rail. Same labels and the same
 * selected fill, so a 30-day window does not become a different chip on a
 * small screen.
 */
function DateWindowControl({
  activeDays,
  onSelect,
  idPrefix,
  dense = false,
  className,
}: {
  activeDays: number | null;
  onSelect: (days: number | null) => void;
  idPrefix: string;
  dense?: boolean;
  className?: string;
}) {
  return (
    <div
      role="radiogroup"
      aria-label="Date"
      className={cn(
        "flex items-center rounded-md border border-foreground/70 p-0.5",
        dense ? "h-8" : "h-11",
        className,
      )}
    >
      {DATE_WINDOWS.map((window) => {
        const selected = activeDays === window.days;
        return (
          <button
            key={window.label}
            type="button"
            role="radio"
            aria-checked={selected}
            onClick={() => onSelect(window.days)}
            data-testid={`${idPrefix}-${window.days ?? "all"}`}
            className={cn(
              "h-full flex-1 rounded font-medium whitespace-nowrap",
              dense ? "px-1 text-xs" : "px-2 text-sm",
              selected
                ? "bg-accent text-sidebar-accent-foreground"
                : "text-foreground hover:bg-accent/60 hover:text-accent-foreground",
            )}
          >
            {window.label}
          </button>
        );
      })}
    </div>
  );
}

/** Mirrors `TOOL_FILTERS` in `sessions-list.tsx`. */
const TOOL_FILTERS: ReadonlyArray<{ label: string; value: TelemetryTool | "" }> = [
  { label: "All", value: "" },
  { label: "Claude", value: "claude" },
  { label: "Codex", value: "codex" },
  { label: "Grok", value: "grok" },
] as const;

/** Search-only speaker facet, built from the one speaker label table. */
const SPEAKER_FILTERS: ReadonlyArray<{
  label: string;
  value: TelemetryTextSpeaker | "";
  title?: string;
}> = [
  { label: "Any", value: "" },
  ...SPEAKERS.map((speaker) => ({
    label: SPEAKER_LABELS[speaker],
    value: speaker,
    title: SPEAKER_TITLES[speaker],
  })),
];

const DAY_MS = 24 * 60 * 60 * 1000;

/** ISO instant `days` back from `now`, or undefined for the "All" window. */
export function sinceForDays(
  days: number | null,
  now: Date = new Date(),
): string | undefined {
  if (days == null) return undefined;
  return new Date(now.getTime() - days * DAY_MS).toISOString();
}

/**
 * Invert {@link sinceForDays} for highlighting the active pill. The stored
 * `since` was computed at click time and is compared against a later `now`,
 * so we snap to the nearest offered window rather than demanding equality.
 */
export function activeWindowDays(
  since: string | undefined,
  now: Date = new Date(),
): number | null {
  if (!since) return null;
  const parsed = new Date(since);
  if (Number.isNaN(parsed.getTime())) return null;
  const elapsedDays = (now.getTime() - parsed.getTime()) / DAY_MS;
  let best: number | null = null;
  let bestDistance = Number.POSITIVE_INFINITY;
  for (const { days } of DATE_WINDOWS) {
    if (days == null) continue;
    const distance = Math.abs(elapsedDays - days);
    if (distance < bestDistance) {
      bestDistance = distance;
      best = days;
    }
  }
  return best;
}

export function defaultSessionFacets(now: Date = new Date()): SessionFacetValue {
  return {
    repoKey: undefined,
    tool: "",
    since: sinceForDays(DEFAULT_SINCE_DAYS, now),
    hasErrors: false,
    hasIssueRef: false,
    showOrphans: false,
    userId: undefined,
    speaker: "",
  };
}

/**
 * The count to print beside a repo: the rows a rolled-up list will actually
 * render, not every session ever recorded in that repo.
 *
 * The rail's counts are read as a promise about the list one click away. The
 * backend's `session_count` includes agent runs the list folds under their
 * parent and `memory:` rows the list has never shown, so a repo could advertise
 * "342" above eighteen rows. `root_session_count` is computed with the list's
 * own family match; the fallback keeps an older backend rendering something
 * rather than a blank. With `orphans` the list is the "No captured parent"
 * view, so the count is that view's (`orphan_root_count`).
 */
export function repoFacetCount(repo: TelemetryRepo, orphans = false): number {
  if (orphans) return repo.orphan_root_count ?? 0;
  return repo.root_session_count ?? repo.session_count;
}

/**
 * The "Not linked" disclosure's own number, in the same unit as the rows
 * above it.
 *
 * It sits in the identical fixed-width numeric column as every linked repo
 * row, and that column means *sessions*. Printing the number of unlinked
 * repos there — "3" under rows reading 142 and 38 — reads as "almost
 * nothing is unattributed" when the disclosure may hold four hundred
 * sessions, and the number drives the decision not to expand.
 */
export function notLinkedSessionCount(
  repos: readonly TelemetryRepo[],
  orphans = false,
): number {
  return repos.reduce((total, repo) => total + repoFacetCount(repo, orphans), 0);
}

/** Hover copy for that count: names both populations, so neither is implied. */
export function notLinkedCountTitle(repos: readonly TelemetryRepo[], orphans = false): string {
  const sessions = notLinkedSessionCount(repos, orphans);
  const unit = orphans ? "run" : "top-level session";
  return `${sessions} ${unit}${sessions === 1 ? "" : "s"} across ${
    repos.length
  } unlinked repo${repos.length === 1 ? "" : "s"}`;
}

/**
 * Agent runs in the repo that are not rows of the default list: the ones
 * folded under a parent (on that parent's page) and the ones listed under "No
 * captured parent". Sessions, not families, so it is the remainder of
 * `session_count` once the listed roots are taken out.
 */
export function foldedRunCount(repo: TelemetryRepo): number {
  if (repo.root_session_count === undefined) return 0;
  return Math.max(0, repo.session_count - repo.root_session_count);
}

/**
 * Hover copy for a repo's count. It names both populations, so the reader who
 * does a double-take at "18" next to a repo they have lived in for a year gets
 * the reconciliation instead of concluding the page lost their data.
 */
export function repoFacetCountTitle(repo: TelemetryRepo, orphans = false): string | undefined {
  if (orphans) {
    const runs = repoFacetCount(repo, true);
    return `${runs} agent run${runs === 1 ? "" : "s"} whose launching session was never captured`;
  }
  const root = repoFacetCount(repo);
  const folded = foldedRunCount(repo);
  if (folded <= 0) return undefined;
  return `${root} session${root === 1 ? "" : "s"} people started · ${folded} agent run${
    folded === 1 ? "" : "s"
  } on their parent's page or with no captured parent`;
}

/**
 * Bare repo name for the rail, plus the owner only when it disambiguates.
 *
 * The rail is 240px wide and also spends width on a folder icon and a count
 * column. Rendering the full `owner/repo` there truncated
 * every repo in one org to the same prefix — "abhirupghosh/sai…",
 * "abhirupghosh/sain…", "abhirupghosh/age…" — so the control that replaced the
 * repo grid could not be used to pick a repo. The owner is near-constant
 * information here; the name is the part that varies, so the name gets the
 * width and the owner returns only when two linked repos would otherwise read
 * identically.
 */
export function repoFacetLabel(
  repo: TelemetryRepo,
  repos: readonly TelemetryRepo[],
): { label: string; owner: string | null } {
  const full = repo.repo_full_name;
  if (!full) return { label: repo.repo_key, owner: null };
  const bareName = (name: string) => name.slice(name.indexOf("/") + 1);
  const bare = bareName(full);
  const collides = repos.some(
    (other) =>
      other.repo_key !== repo.repo_key &&
      !!other.repo_full_name &&
      bareName(other.repo_full_name) === bare,
  );
  if (!collides) return { label: bare, owner: null };
  return { label: bare, owner: repo.repo_owner ?? full.slice(0, full.indexOf("/")) };
}

/** Haystack for the repo filter: the visible label plus the full identity. */
function repoSearchText(repo: TelemetryRepo, pool: readonly TelemetryRepo[]): string {
  const { label, owner } = repoFacetLabel(repo, pool);
  const parts = [label, owner, repo.repo_full_name, repo.repo_owner, repo.repo_key];
  if (repo.repo_key === UNATTRIBUTED_REPO_KEY) parts.push("Unattributed");
  return parts
    .filter((part): part is string => Boolean(part))
    .join(" ")
    .toLowerCase();
}

function matchesQuery(text: string, query: string): boolean {
  const q = query.trim().toLowerCase();
  return q.length === 0 || text.toLowerCase().includes(q);
}

/**
 * Cap for a facet's rows. Tall enough to scan a handful of names, short
 * enough that the groups below stay on screen.
 */
const FACET_LIST_CLASS = "max-h-64 space-y-0.5 overflow-y-auto overscroll-contain";

/**
 * Whether the query is narrowed at all — which is *not* what
 * {@link countActiveFacets} answers, and the difference is load-bearing for
 * the empty state.
 *
 * `countActiveFacets` measures distance from {@link defaultSessionFacets} for
 * the `Filters (N)` badge. It reads both edge cases backwards for this
 * purpose: the default 30-day window counts as zero (yet it narrows, and is
 * the single most likely reason a list came back empty), while picking "All"
 * counts as one (yet it narrows nothing).
 *
 * `showOrphans` narrows in list mode: it swaps the list for the few agent runs
 * with no captured parent, which is a likely reason a list came back empty.
 */
export function isNarrowed(
  value: SessionFacetValue,
  mode: FacetMode = "list",
): boolean {
  const searching = mode === "search";
  return Boolean(
    value.repoKey ||
      value.tool ||
      value.since ||
      // List-only: the toggle is inert while searching, so a value left on
      // from the list cannot be what emptied a search.
      (!searching && value.hasErrors) ||
      (!searching && value.showOrphans) ||
      value.hasIssueRef ||
      value.userId ||
      // Speaker only filters search: in list mode the facet is hidden, and a
      // value left over from a cleared query narrows nothing.
      (searching && value.speaker),
  );
}

/**
 * How many facets the reader has set, for the mobile `Filters (N)` label.
 *
 * In list mode that is the distance from {@link defaultSessionFacets} (the
 * default 30-day window counts zero, "All" counts one). In search mode the
 * default window is all time, so a window counts only when one is set, and
 * the list-only toggles — inert while searching — never count. Speaker
 * counts only in search mode, the only mode that shows it.
 */
export function countActiveFacets(
  value: SessionFacetValue,
  now: Date = new Date(),
  mode: FacetMode = "list",
): number {
  const searching = mode === "search";
  let count = 0;
  if (value.repoKey) count += 1;
  if (value.tool) count += 1;
  if (searching ? Boolean(value.since) : activeWindowDays(value.since, now) !== DEFAULT_SINCE_DAYS)
    count += 1;
  if (!searching && value.hasErrors) count += 1;
  if (value.hasIssueRef) count += 1;
  if (!searching && value.showOrphans) count += 1;
  if (value.userId) count += 1;
  if (searching && value.speaker) count += 1;
  return count;
}

/** Which surface the rail drives. */
export type FacetMode = "list" | "search";

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export interface SessionFacetsProps {
  repos: TelemetryRepo[];
  value: SessionFacetValue;
  onChange: (next: SessionFacetValue) => void;
  /** Which surface the facets drive. Search adds Speaker, idles list-only signals. */
  mode?: FacetMode;
  /** The page's Mine / Team scope; decides what the Person facet offers. */
  scope?: TranscriptScope;
  /** Teammates for the Person facet under Team scope. */
  team?: TelemetryTeamMember[];
  /**
   * Message from a non-404 failure of the repo rollup fetch. The Repo facet
   * degrades to a retryable notice; every other facet, and the session list
   * the caller renders beside this rail, is unaffected.
   */
  reposError?: string | null;
  /** True when `/telemetry/repos` 404s — the backend half isn't deployed. */
  reposRollout?: boolean;
  onRetryRepos?: () => void;
  /**
   * Message from a failed teammate lookup. The Person facet shows a
   * retryable notice rather than a one-person "Everyone" list.
   */
  teamError?: string | null;
  onRetryTeam?: () => void;
  /**
   * How many agent runs have no captured parent under the facets the reader
   * set (`/telemetry/sessions/count?orphans=true`), printed beside the toggle
   * so the number is the length of the list it opens and none is silently
   * gone. Omitted or null prints no number.
   */
  orphanCount?: number | null;
  /**
   * Desktop starts with the rail open. The empty sessions page passes false
   * so a list with nothing in it is not a column of unused filters.
   */
  initiallyOpen?: boolean;
  className?: string;
}

export function SessionFacets({
  repos,
  value,
  onChange,
  mode = "list",
  scope = "mine",
  team = [],
  reposError = null,
  reposRollout = false,
  onRetryRepos,
  teamError = null,
  onRetryTeam,
  orphanCount = null,
  initiallyOpen = true,
  className,
}: SessionFacetsProps) {
  // The rail is one disclosure. Phone starts closed. Desktop starts open
  // unless the caller is an empty list, which would rather lead with the
  // result than with every filter. One DOM tree, hidden by class.
  const [mobileOpen, setMobileOpen] = useState(false);
  const [repoQuery, setRepoQuery] = useState("");
  const [personQuery, setPersonQuery] = useState("");
  const notLinkedRef = useRef<HTMLDetailsElement>(null);
  const activeCount = countActiveFacets(value, new Date(), mode);
  const activeDays = activeWindowDays(value.since);
  const searching = mode === "search";
  // The repo counts promise the list one click away, so they follow the view
  // the list is in. Search ignores the toggle, and so do they.
  const orphanView = !searching && value.showOrphans;

  const isLinked = (repo: TelemetryRepo) =>
    repo.repo_key !== UNATTRIBUTED_REPO_KEY &&
    repo.matched &&
    !repo.ambiguous &&
    !!repo.repo_full_name;

  const linked = repos.filter(isLinked);
  // Unattributed sorts last: it is the absence of a repo, not a worse repo.
  const notLinked = repos
    .filter((repo) => !isLinked(repo))
    .sort((a, b) => {
      const aNone = a.repo_key === UNATTRIBUTED_REPO_KEY ? 1 : 0;
      const bNone = b.repo_key === UNATTRIBUTED_REPO_KEY ? 1 : 0;
      return aNone - bNone;
    });

  function patch(next: Partial<SessionFacetValue>) {
    onChange({ ...value, ...next });
  }

  const repoQueryActive = repoQuery.trim().length > 0;
  const linkedVisible = linked.filter((repo) =>
    matchesQuery(repoSearchText(repo, linked), repoQuery),
  );
  const notLinkedVisible = notLinked.filter((repo) =>
    matchesQuery(repoSearchText(repo, notLinked), repoQuery),
  );
  const teamVisible = team.filter((member) => matchesQuery(member.name, personQuery));

  // A match inside "Not linked" is invisible while the disclosure is shut.
  // Open it for the search without taking over the control the rest of the time.
  useEffect(() => {
    const node = notLinkedRef.current;
    if (!node || !repoQueryActive || notLinkedVisible.length === 0) return;
    node.open = true;
  }, [repoQueryActive, notLinkedVisible.length]);

  return (
    <div
      // `self-start` is load-bearing: the grid stretches this column to the
      // session list, and a stretched item is already as tall as its row, so
      // sticky would have nothing to stick against.
      className={cn(
        "min-w-0 lg:sticky lg:top-4 lg:z-10 lg:max-h-[calc(100dvh-4rem)] lg:self-start lg:overflow-y-auto lg:overscroll-contain lg:bg-bg-canvas",
        className,
      )}
      data-testid="session-facets"
    >
      <div
        className={cn(
          "mb-3 flex flex-wrap items-center gap-2",
          initiallyOpen && "lg:hidden",
        )}
      >
        <button
          type="button"
          onClick={() => setMobileOpen((prev) => !prev)}
          aria-expanded={mobileOpen}
          className={cn(
            "inline-flex h-11 items-center gap-2 rounded-md border border-foreground/70 px-3 text-sm font-medium sm:h-8",
            "text-foreground transition-colors hover:bg-accent hover:text-accent-foreground",
          )}
          data-testid="session-facets-mobile-toggle"
        >
          <SlidersHorizontal aria-hidden className="size-3.5" />
          {activeCount > 0 ? `Filters (${activeCount})` : "Filters"}
        </button>
      </div>

      <div
        className={cn(
          "flex-col gap-4",
          mobileOpen ? "flex" : "hidden",
          initiallyOpen && "lg:flex",
        )}
      >
        {/* ---------------- Repo ---------------- */}
        <FacetSection title="Repo">
          <FacetSearch
            label="Search repos"
            value={repoQuery}
            onValueChange={setRepoQuery}
            testId="session-facet-repo-search"
          />
          <ClearChoice
            label="All repos"
            selected={!value.repoKey}
            onSelect={() => patch({ repoKey: undefined })}
            testId="session-facet-repo-all"
          />
          {/* Scoped to this section on purpose: losing the rollup costs the
              reader the ability to filter by repo and nothing more. It used
              to replace the whole page, session list included. */}
          {reposRollout && (
            <p
              className="px-2 py-1 text-xs text-muted-foreground"
              data-testid="session-facet-repo-rollout"
            >
              Repo grouping is rolling out — sessions below are unfiltered.
            </p>
          )}
          {reposError && (
            <div
              className="flex flex-wrap items-center gap-2 px-2 py-1"
              data-testid="session-facet-repo-error"
            >
              <span className="text-xs text-muted-foreground">
                Failed to load repos.
              </span>
              {onRetryRepos && (
                <button
                  type="button"
                  onClick={onRetryRepos}
                  className="text-xs font-medium text-primary underline-offset-4 hover:underline"
                  data-testid="transcripts-repos-error-retry"
                >
                  Retry
                </button>
              )}
            </div>
          )}
          <div className={FACET_LIST_CLASS} data-testid="session-facet-repo-list">
            {linkedVisible.map((repo) => {
              const { label, owner } = repoFacetLabel(repo, linked);
              return (
                // No GitHub link here on purpose: a navigation action sitting
                // inside a filter control steals ~20px from the label it is
                // meant to annotate, and it fires a different verb than every
                // other row in the rail. Repo → GitHub lives in the repo page
                // header (`transcripts/repo/[repo_key]`), one click away.
                <FacetRow
                  key={repo.repo_key}
                  icon={<FolderGit2 aria-hidden className="size-3.5 shrink-0" />}
                  label={label}
                  // The truncated label can never be the only copy of the
                  // full identity — hover and the a11y name both carry it.
                  labelTitle={repo.repo_full_name ?? repo.repo_key}
                  owner={owner}
                  count={repoFacetCount(repo, orphanView)}
                  countTitle={repoFacetCountTitle(repo, orphanView)}
                  selected={value.repoKey === repo.repo_key}
                  onSelect={() => patch({ repoKey: repo.repo_key })}
                  testId="session-facet-repo"
                  repoKey={repo.repo_key}
                />
              );
            })}

            {notLinkedVisible.length > 0 && (
              // Shaped like a facet row, not like a caption: it *is* one more
              // way to narrow the list, and styling it as fine print told the
              // reader the opposite. `group` sits on the <details> so
              // `group-open:` can rotate the chevron; `list-none` plus the
              // explicit ::-webkit-details-marker reset kills the default
              // disclosure triangle, since we draw our own.
              <details
                ref={notLinkedRef}
                className="group pt-1"
                data-testid="session-facet-not-linked"
              >
                <summary className="flex min-h-10 w-full cursor-pointer list-none items-center gap-1.5 rounded-md px-2 py-1 text-left text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground [&::-webkit-details-marker]:hidden">
                  <ChevronRight
                    aria-hidden
                    className="size-3.5 shrink-0 transition-transform group-open:rotate-90"
                  />
                  <span className="min-w-0 flex-1 truncate">Not linked</span>
                  <span
                    // Same fixed column as the linked rows above, so the two
                    // groups' counts line up down the rail — which means it
                    // has to carry the same unit they do: sessions, not repos.
                    className="feel-tabular w-9 shrink-0 text-right text-xs"
                    title={notLinkedCountTitle(notLinkedVisible, orphanView)}
                    data-testid="session-facet-not-linked-count"
                  >
                    {notLinkedSessionCount(notLinkedVisible, orphanView)}
                  </span>
                </summary>
                <div className="space-y-0.5 pt-1">
                  {notLinkedVisible.map((repo) => (
                    <FacetRow
                      key={repo.repo_key}
                      label={
                        repo.repo_key === UNATTRIBUTED_REPO_KEY
                          ? "Unattributed"
                          : repo.repo_key
                      }
                      count={repoFacetCount(repo, orphanView)}
                      countTitle={repoFacetCountTitle(repo, orphanView)}
                      badge={
                        repo.repo_key === UNATTRIBUTED_REPO_KEY ? null : (
                          <NotLinkedBadge ambiguous={repo.ambiguous} />
                        )
                      }
                      selected={value.repoKey === repo.repo_key}
                      onSelect={() => patch({ repoKey: repo.repo_key })}
                      testId="session-facet-repo"
                      repoKey={repo.repo_key}
                    />
                  ))}
                </div>
              </details>
            )}
            {repoQueryActive && linkedVisible.length === 0 && notLinkedVisible.length === 0 && (
              <p
                className="px-2 py-1 text-xs text-muted-foreground"
                data-testid="session-facet-repo-empty"
              >
                No matching repos
              </p>
            )}
          </div>
        </FacetSection>

        {/* ---------------- Person ---------------- */}
        <FacetSection title="Person">
          {scope === "team" ? (
            <>
              <FacetSearch
                label="Search people"
                value={personQuery}
                onValueChange={setPersonQuery}
                testId="session-facet-person-search"
              />
              <ClearChoice
                label="Everyone"
                selected={!value.userId}
                onSelect={() => patch({ userId: undefined })}
                testId="session-facet-person-all"
              />
              {teamError && (
                <div
                  className="flex flex-wrap items-center gap-2 px-2 py-1"
                  data-testid="session-facet-person-error"
                  title={teamError}
                >
                  <span className="text-xs text-muted-foreground">
                    Failed to load teammates.
                  </span>
                  {onRetryTeam && (
                    <button
                      type="button"
                      onClick={onRetryTeam}
                      className="text-xs font-medium text-primary underline-offset-4 hover:underline"
                      data-testid="session-facet-person-retry"
                    >
                      Retry
                    </button>
                  )}
                </div>
              )}
              <div className={FACET_LIST_CLASS} data-testid="session-facet-person-list">
                {teamVisible.map((member) => (
                  <FacetRow
                    key={member.user_id}
                    label={member.name}
                    labelTitle={member.name}
                    selected={value.userId === member.user_id}
                    onSelect={() => patch({ userId: member.user_id })}
                    testId="session-facet-person-member"
                  />
                ))}
                {personQuery.trim() && teamVisible.length === 0 && (
                  <p className="px-2 py-1 text-xs text-muted-foreground">
                    No matching people
                  </p>
                )}
              </div>
            </>
          ) : (
            <span
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-foreground/70 bg-accent px-2.5 text-xs font-medium text-sidebar-accent-foreground"
              aria-disabled="true"
              title="Switch to Team to see and filter by teammates."
              data-testid="session-facet-person"
            >
              <Lock aria-hidden className="size-3" />
              You
            </span>
          )}
        </FacetSection>

        {/* ---------------- Speaker (search only) ---------------- */}
        {mode === "search" && (
          <FacetSection title="Speaker">
            <div className="flex flex-wrap gap-1.5">
              {SPEAKER_FILTERS.map((filter) => (
                <Pill
                  key={filter.label}
                  label={filter.label}
                  title={filter.title}
                  selected={(value.speaker ?? "") === filter.value}
                  onSelect={() => patch({ speaker: filter.value })}
                  testId={`session-facet-speaker-${filter.value || "any"}`}
                />
              ))}
            </div>
          </FacetSection>
        )}

        {/* ---------------- Tool ---------------- */}
        <FacetSection title="Tool">
          <div
            role="radiogroup"
            aria-label="Tool"
            className="mx-2 flex h-8 items-center rounded-md border border-foreground/70 p-0.5"
          >
            {TOOL_FILTERS.map((filter) => {
              const selected = (value.tool ?? "") === filter.value;
              return (
                <button
                  key={filter.label}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  onClick={() => patch({ tool: filter.value })}
                  data-testid={`session-facet-tool-${filter.value || "all"}`}
                  className={cn(
                    "h-full flex-1 rounded px-1 text-xs font-medium whitespace-nowrap",
                    selected
                      ? "bg-accent text-sidebar-accent-foreground"
                      : "text-muted-foreground hover:bg-accent/60 hover:text-accent-foreground",
                  )}
                >
                  {filter.label}
                </button>
              );
            })}
          </div>
        </FacetSection>

        {/* ---------------- Toggles ---------------- */}
        <FacetSection title="Signals">
          {/* "Blocked or stuck", not "Has errors": the predicate behind it
              is hook blocks + tool denials + a detected stuck loop, which
              is also exactly what the row's own chip says ("N blocked" /
              "stuck loop"). A failed tool result is not in it and must not
              be implied to be — and widening it to every `tool_error`
              would fire on a grep that matched nothing, which is no signal
              at all. If a curated tool-failure signal is wanted it needs
              its own maintained counter on `telemetry_fact_sessions`. */}
          <Toggle
            label="Blocked or stuck"
            title={
              searching
                ? "Applies to the session list, not to search."
                : "Hook blocks, tool denials, or a detected stuck loop."
            }
            checked={value.hasErrors}
            disabled={searching}
            onChange={(checked) => patch({ hasErrors: checked })}
            testId="session-facet-has-errors"
          />
          <Toggle
            label={searching ? "Has linked PR" : "Has issue/PR link"}
            title={
              searching
                ? "Only session families in which some session linked a pull request."
                : undefined
            }
            checked={value.hasIssueRef}
            onChange={(checked) => patch({ hasIssueRef: checked })}
            testId="session-facet-has-issue-ref"
          />
          {/* Not "show subagent runs": an agent run with a captured parent is
              never a row here, it lives on its parent's page. This lists the
              only ones that have no such page, and only them. */}
          <Toggle
            label="No captured parent"
            title={
              searching
                ? "Search covers every session; a match in an agent run shows under the session that started it."
                : "Only agent runs whose launching session was never captured: subagents of a session the daemon did not upload, and runs a program started (codex exec, Codex launched by Claude Code). Every other agent run is on its parent's page."
            }
            checked={value.showOrphans}
            disabled={searching}
            onChange={(checked) => patch({ showOrphans: checked })}
            testId="session-facet-show-orphans"
            count={orphanCount}
          />
        </FacetSection>

        {/* ---------------- Date ---------------- */}
        <FacetSection title="Date">
          <DateWindowControl
            activeDays={activeDays}
            onSelect={(days) => patch({ since: sinceForDays(days) })}
            idPrefix="session-facet-date"
            dense
            className="mx-2"
          />
        </FacetSection>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

function FacetSearch({
  label,
  value,
  onValueChange,
  testId,
}: {
  label: string;
  value: string;
  onValueChange: (next: string) => void;
  testId: string;
}) {
  return (
    <div className="px-2">
      <SearchField
        aria-label={label}
        placeholder={label}
        value={value}
        onValueChange={onValueChange}
        data-testid={testId}
        variant="contrast"
        className="w-full"
        type="search"
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            onValueChange("");
          }
        }}
      />
    </div>
  );
}

function FacetSection({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-1">
      <p className="px-2 text-xs text-muted-foreground">{title}</p>
      <div className="space-y-3">{children}</div>
    </div>
  );
}

/**
 * The "clear this facet" control. Same segmented shell as Tool and Date,
 * sized to the label. A full-width selected row read as a primary button.
 */
function ClearChoice({
  label,
  selected,
  onSelect,
  testId,
}: {
  label: string;
  selected: boolean;
  onSelect: () => void;
  testId: string;
}) {
  return (
    <div className="mx-2 inline-flex h-8 w-fit items-center rounded-md border border-foreground/70 p-0.5">
      <button
        type="button"
        onClick={onSelect}
        aria-pressed={selected}
        data-testid={testId}
        className={cn(
          "h-full rounded px-2.5 text-sm font-medium whitespace-nowrap",
          selected
            ? "bg-accent font-medium text-sidebar-accent-foreground"
            : "text-muted-foreground hover:bg-accent/60 hover:text-accent-foreground",
        )}
      >
        {label}
      </button>
    </div>
  );
}

function FacetRow({
  label,
  labelTitle,
  owner,
  count,
  countTitle: countHint,
  icon,
  badge,
  selected,
  onSelect,
  testId,
  repoKey,
}: {
  label: string;
  /** Full identity behind a truncated label — hover *and* accessible name. */
  labelTitle?: string;
  /** Rendered only when the bare label would collide with another row's. */
  owner?: string | null;
  count?: number;
  countTitle?: string;
  icon?: React.ReactNode;
  badge?: React.ReactNode;
  selected: boolean;
  onSelect: () => void;
  testId: string;
  repoKey?: string;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={selected}
      // The visible label may be truncated or shortened to the bare repo
      // name; the accessible name stays the whole identity.
      aria-label={labelTitle && labelTitle !== label ? labelTitle : undefined}
      title={labelTitle}
      data-testid={testId}
      data-repo-key={repoKey}
      className={cn(
        "flex min-h-10 w-full items-center gap-1.5 rounded-md px-2 py-1 text-left text-sm transition-colors",
        // Selected is the accent wash, the same cue as a productivity chip.
        // Unselected hover stays at `accent/60` so a pointer on a resting row
        // never matches the selected fill. The selected row keeps its own
        // hover so it does not go inert under the pointer.
        selected
          ? "border border-foreground/70 bg-accent font-medium text-sidebar-accent-foreground hover:bg-accent"
          : "border border-transparent text-muted-foreground hover:bg-accent/60 hover:text-accent-foreground",
      )}
    >
      {icon ?? (
        <span
          aria-hidden
          className={cn(
            "size-4 shrink-0 rounded-sm border",
            selected ? "border-foreground bg-foreground" : "border-muted-foreground bg-transparent",
          )}
        />
      )}
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="truncate">{label}</span>
        {owner && (
          <span
            className={cn(
              "truncate text-3xs leading-tight",
              selected ? "text-sidebar-accent-foreground" : "text-muted-foreground",
            )}
            data-testid="session-facet-repo-owner"
          >
            {owner}
          </span>
        )}
      </span>
      {badge}
      {count !== undefined && (
        <span
          // Fixed, right-aligned column: without it a four-digit count
          // steals width from the label it is supposed to annotate, and
          // the counts never line up down the rail.
          className={cn(
            "feel-tabular w-9 shrink-0 text-right text-xs",
            selected ? "text-sidebar-accent-foreground" : "text-muted-foreground",
          )}
          title={countHint}
          data-testid="session-facet-repo-count"
        >
          {count}
        </span>
      )}
    </button>
  );
}

/**
 * Text-labelled (never colour-only) marker for a derived key the backend
 * couldn't resolve to exactly one GitHub repo. "Not linked" rather than the
 * old "UNMATCHED": the reader's question is whether they can click through to
 * GitHub, not what the matcher's internal verdict was called.
 */
function NotLinkedBadge({ ambiguous }: { ambiguous: boolean }) {
  return (
    <span
      className="shrink-0 rounded border border-border px-1 py-px text-3xs font-medium text-muted-foreground"
      title={
        ambiguous
          ? "This key matched more than one repo; pick the right one to link it."
          : "This folder name didn't resolve to a linked GitHub repository."
      }
    >
      {ambiguous ? "ambiguous" : "Not linked"}
    </span>
  );
}

function Pill({
  label,
  title,
  selected,
  onSelect,
  testId,
  className,
}: {
  label: string;
  title?: string;
  selected: boolean;
  onSelect: () => void;
  testId: string;
  className?: string;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={selected}
      title={title}
      data-testid={testId}
      className={cn(
        "rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
        className,
        selected
          ? "border-foreground/70 bg-accent text-sidebar-accent-foreground"
          : "border-transparent text-muted-foreground hover:bg-accent/60 hover:text-accent-foreground",
      )}
    >
      {label}
    </button>
  );
}

function Toggle({
  label,
  title,
  checked,
  disabled,
  onChange,
  testId,
  count,
}: {
  label: string;
  /** Hover copy naming exactly what the signal counts, when the label can't. */
  title?: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
  testId: string;
  /** Rows the toggle leads to, in the repo rows' numeric column. */
  count?: number | null;
}) {
  return (
    <label
      className={cn(
        "flex min-h-10 cursor-pointer items-center gap-1.5 rounded-md px-2 py-1 text-sm",
        checked
          ? "bg-accent font-medium text-accent-foreground"
          : "text-muted-foreground hover:bg-accent/60 hover:text-accent-foreground",
        disabled && "pointer-events-none opacity-50",
      )}
      title={title}
    >
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
        data-testid={testId}
        className="sr-only"
      />
      <span
        aria-hidden
        className={cn(
          "size-6 shrink-0 rounded-sm border",
          checked ? "border-primary bg-primary" : "border-foreground/70 bg-transparent",
        )}
      />
      <span className="min-w-0 flex-1">{label}</span>
      {count != null && (
        <span
          className="feel-tabular w-9 shrink-0 text-right text-xs"
          data-testid={`${testId}-count`}
        >
          {count}
        </span>
      )}
    </label>
  );
}
