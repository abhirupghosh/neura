"use client";

/**
 * Facet rail for the `/transcripts` recent-sessions list.
 *
 * Deliberately *pure*: props in, one `onChange` out, and no data hooks — the
 * repo rows arrive from the caller's `useTelemetryRepos()`. That is what lets
 * the fixture page mount this rail against synthetic data through the exact
 * production markup, and what keeps it renderable while the page is in
 * message-search mode (disabled, but present, so the layout doesn't reflow).
 *
 * The Person facet is a locked chip rather than a selector on purpose:
 * `GET /api/telemetry/sessions` is unconditionally self-scoped server-side,
 * so there is nothing to choose. Rendering a dead control would be a lie;
 * rendering nothing would hide the scope. A locked chip says both.
 */

import { useState } from "react";
import { ExternalLink, FolderGit2, Lock, SlidersHorizontal } from "lucide-react";

import {
  UNATTRIBUTED_REPO_KEY,
  type TelemetryRepo,
  type TelemetryTool,
} from "@/lib/api/telemetry";
import { cn } from "@/lib/utils";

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
  hasIssueRef: boolean;
  showSubagentRuns: boolean;
}

/** Landing-page default window. Other surfaces keep their own. */
export const DEFAULT_SINCE_DAYS = 30;

const DATE_WINDOWS: ReadonlyArray<{ label: string; days: number | null }> = [
  { label: "Last 24h", days: 1 },
  { label: "7d", days: 7 },
  { label: "30d", days: 30 },
  { label: "All", days: null },
] as const;

/** Mirrors `TOOL_FILTERS` in `sessions-list.tsx`. */
const TOOL_FILTERS: ReadonlyArray<{ label: string; value: TelemetryTool | "" }> = [
  { label: "All", value: "" },
  { label: "Claude", value: "claude" },
  { label: "Codex", value: "codex" },
  { label: "Grok", value: "grok" },
] as const;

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
    showSubagentRuns: false,
  };
}

/**
 * The count to print beside a repo: the rows a rolled-up list will actually
 * render, not every session ever recorded in that repo.
 *
 * The rail's counts are read as a promise about the list one click away. The
 * backend's `session_count` includes subagent runs the list folds under their
 * parent and `memory:` rows the list has never shown, so a repo could advertise
 * "342" above eighteen rows. `root_session_count` is computed with the list's
 * own predicate; the fallback keeps an older backend rendering something
 * rather than a blank.
 */
export function repoFacetCount(repo: TelemetryRepo): number {
  return repo.root_session_count ?? repo.session_count;
}

/** Subagent runs the rolled-up list folds under a parent rather than listing. */
export function foldedRunCount(repo: TelemetryRepo): number {
  if (repo.root_session_count === undefined) return 0;
  return Math.max(0, repo.session_count - repo.root_session_count);
}

/**
 * Hover copy for a repo's count. It names both populations, so the reader who
 * does a double-take at "18" next to a repo they have lived in for a year gets
 * the reconciliation instead of concluding the page lost their data.
 */
export function repoFacetCountTitle(repo: TelemetryRepo): string | undefined {
  const root = repoFacetCount(repo);
  const folded = foldedRunCount(repo);
  if (folded <= 0) return undefined;
  return `${root} top-level session${root === 1 ? "" : "s"} · ${folded} subagent run${
    folded === 1 ? "" : "s"
  } folded under their parent`;
}

/**
 * Bare repo name for the rail, plus the owner only when it disambiguates.
 *
 * The rail is 240px wide and also spends width on a folder icon, a count
 * column and a link button. Rendering the full `owner/repo` there truncated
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
 * `showSubagentRuns` is absent on purpose: it widens the result set, so it can
 * never be the reason rows are missing.
 */
export function isNarrowed(value: SessionFacetValue): boolean {
  return Boolean(
    value.repoKey ||
      value.tool ||
      value.since ||
      value.hasErrors ||
      value.hasIssueRef,
  );
}

/**
 * How many facets differ from {@link defaultSessionFacets}. Drives the mobile
 * `Filters (N)` label.
 */
export function countActiveFacets(
  value: SessionFacetValue,
  now: Date = new Date(),
): number {
  let count = 0;
  if (value.repoKey) count += 1;
  if (value.tool) count += 1;
  if (activeWindowDays(value.since, now) !== DEFAULT_SINCE_DAYS) count += 1;
  if (value.hasErrors) count += 1;
  if (value.hasIssueRef) count += 1;
  if (value.showSubagentRuns) count += 1;
  return count;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export interface SessionFacetsProps {
  repos: TelemetryRepo[];
  value: SessionFacetValue;
  onChange: (next: SessionFacetValue) => void;
  /** True when the caller may read other people's sessions. Always false today. */
  canReadOrg?: boolean;
  /** Rendered but inert — used while the page is showing message-search hits. */
  disabled?: boolean;
  /**
   * Message from a non-404 failure of the repo rollup fetch. The Repo facet
   * degrades to a retryable notice; every other facet, and the session list
   * the caller renders beside this rail, is unaffected.
   */
  reposError?: string | null;
  /** True when `/telemetry/repos` 404s — the backend half isn't deployed. */
  reposRollout?: boolean;
  onRetryRepos?: () => void;
  className?: string;
}

export function SessionFacets({
  repos,
  value,
  onChange,
  canReadOrg = false,
  disabled = false,
  reposError = null,
  reposRollout = false,
  onRetryRepos,
  className,
}: SessionFacetsProps) {
  // Below `lg` the rail is a disclosure above the list rather than a column.
  // One DOM tree, hidden by class — duplicating the sections for two
  // breakpoints would duplicate every label in the accessibility tree too.
  const [mobileOpen, setMobileOpen] = useState(false);
  const activeCount = countActiveFacets(value);
  const activeDays = activeWindowDays(value.since);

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

  return (
    <div className={cn("min-w-0", className)} data-testid="session-facets">
      <button
        type="button"
        onClick={() => setMobileOpen((prev) => !prev)}
        aria-expanded={mobileOpen}
        disabled={disabled}
        className={cn(
          "mb-3 inline-flex h-9 items-center gap-2 rounded-md border px-3 text-sm font-medium lg:hidden",
          "text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground",
          "disabled:pointer-events-none disabled:opacity-50",
        )}
        data-testid="session-facets-mobile-toggle"
      >
        <SlidersHorizontal aria-hidden className="size-3.5" />
        Filters ({activeCount})
      </button>

      <div
        className={cn(
          mobileOpen ? "block" : "hidden",
          "space-y-5 lg:block",
          disabled && "pointer-events-none opacity-60",
        )}
        aria-disabled={disabled || undefined}
      >
        {/* ---------------- Repo ---------------- */}
        <FacetSection title="Repo">
          <FacetRow
            label="All repos"
            selected={!value.repoKey}
            disabled={disabled}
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
                  disabled={disabled}
                  className="text-xs font-medium text-primary underline-offset-4 hover:underline disabled:pointer-events-none disabled:opacity-50"
                  data-testid="transcripts-repos-error-retry"
                >
                  Retry
                </button>
              )}
            </div>
          )}
          {linked.map((repo) => {
            const { label, owner } = repoFacetLabel(repo, linked);
            return (
              <div key={repo.repo_key} className="flex items-center gap-1">
                <FacetRow
                  className="min-w-0 flex-1"
                  icon={<FolderGit2 aria-hidden className="size-3.5 shrink-0" />}
                  label={label}
                  // The truncated label can never be the only copy of the
                  // full identity — hover and the a11y name both carry it.
                  labelTitle={repo.repo_full_name ?? repo.repo_key}
                  owner={owner}
                  count={repoFacetCount(repo)}
                  countTitle={repoFacetCountTitle(repo)}
                  selected={value.repoKey === repo.repo_key}
                  disabled={disabled}
                  onSelect={() => patch({ repoKey: repo.repo_key })}
                  testId="session-facet-repo"
                  repoKey={repo.repo_key}
                />
                <a
                  href={`https://github.com/${repo.repo_full_name}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={`Open ${repo.repo_full_name} on GitHub`}
                  className="inline-flex size-6 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  <ExternalLink aria-hidden className="size-3.5" />
                </a>
              </div>
            );
          })}

          {notLinked.length > 0 && (
            <details className="pt-1" data-testid="session-facet-not-linked">
              <summary className="cursor-pointer list-none text-xs text-muted-foreground hover:text-foreground">
                Not linked ({notLinked.length})
              </summary>
              <div className="space-y-0.5 pt-1">
                {notLinked.map((repo) => (
                  <FacetRow
                    key={repo.repo_key}
                    label={
                      repo.repo_key === UNATTRIBUTED_REPO_KEY
                        ? "Unattributed"
                        : repo.repo_key
                    }
                    count={repoFacetCount(repo)}
                    countTitle={repoFacetCountTitle(repo)}
                    badge={
                      repo.repo_key === UNATTRIBUTED_REPO_KEY ? null : (
                        <NotLinkedBadge ambiguous={repo.ambiguous} />
                      )
                    }
                    selected={value.repoKey === repo.repo_key}
                    disabled={disabled}
                    onSelect={() => patch({ repoKey: repo.repo_key })}
                    testId="session-facet-repo"
                    repoKey={repo.repo_key}
                  />
                ))}
              </div>
            </details>
          )}
        </FacetSection>

        {/* ---------------- Person ---------------- */}
        <FacetSection title="Person">
          <span
            className="inline-flex items-center gap-1.5 rounded-full border border-border bg-muted px-2.5 py-1 text-xs text-muted-foreground"
            aria-disabled="true"
            title={canReadOrg ? undefined : "Admins can filter by teammate."}
            data-testid="session-facet-person"
          >
            <Lock aria-hidden className="size-3" />
            You
          </span>
        </FacetSection>

        {/* ---------------- Tool ---------------- */}
        <FacetSection title="Tool">
          <div className="flex flex-wrap gap-1.5">
            {TOOL_FILTERS.map((filter) => (
              <Pill
                key={filter.label}
                label={filter.label}
                selected={(value.tool ?? "") === filter.value}
                disabled={disabled}
                onSelect={() => patch({ tool: filter.value })}
                testId={`session-facet-tool-${filter.value || "all"}`}
              />
            ))}
          </div>
        </FacetSection>

        {/* ---------------- Toggles ---------------- */}
        <FacetSection title="Signals">
          <Toggle
            label="Has errors"
            checked={value.hasErrors}
            disabled={disabled}
            onChange={(checked) => patch({ hasErrors: checked })}
            testId="session-facet-has-errors"
          />
          <Toggle
            label="Has issue/PR link"
            checked={value.hasIssueRef}
            disabled={disabled}
            onChange={(checked) => patch({ hasIssueRef: checked })}
            testId="session-facet-has-issue-ref"
          />
          <Toggle
            label="Show subagent runs"
            checked={value.showSubagentRuns}
            disabled={disabled}
            onChange={(checked) => patch({ showSubagentRuns: checked })}
            testId="session-facet-show-subagent-runs"
          />
        </FacetSection>

        {/* ---------------- Date ---------------- */}
        <FacetSection title="Date">
          <div className="flex flex-wrap gap-1.5">
            {DATE_WINDOWS.map((window) => (
              <Pill
                key={window.label}
                label={window.label}
                selected={activeDays === window.days}
                disabled={disabled}
                onSelect={() => patch({ since: sinceForDays(window.days) })}
                testId={`session-facet-date-${window.days ?? "all"}`}
              />
            ))}
          </div>
        </FacetSection>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

function FacetSection({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section className="space-y-1.5">
      <h2 className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
        {title}
      </h2>
      <div className="space-y-0.5">{children}</div>
    </section>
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
  disabled,
  onSelect,
  testId,
  repoKey,
  className,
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
  disabled?: boolean;
  onSelect: () => void;
  testId: string;
  repoKey?: string;
  className?: string;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      disabled={disabled}
      aria-pressed={selected}
      // The visible label may be truncated or shortened to the bare repo
      // name; the accessible name stays the whole identity.
      aria-label={labelTitle && labelTitle !== label ? labelTitle : undefined}
      title={labelTitle}
      data-testid={testId}
      data-repo-key={repoKey}
      className={cn(
        "flex min-h-[32px] w-full items-center gap-1.5 rounded-md px-2 py-1 text-left text-sm transition-colors",
        "disabled:pointer-events-none disabled:opacity-50",
        selected
          ? "bg-accent font-medium text-accent-foreground"
          : "text-muted-foreground hover:bg-accent/50 hover:text-foreground",
        className,
      )}
    >
      {icon}
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="truncate">{label}</span>
        {owner && (
          <span
            className="truncate text-[10px] leading-tight text-muted-foreground"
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
          className="w-9 shrink-0 text-right text-xs text-muted-foreground"
          style={{ fontVariantNumeric: "tabular-nums" }}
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
      className="shrink-0 rounded border border-border px-1 py-px text-[10px] font-medium text-muted-foreground"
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
  selected,
  disabled,
  onSelect,
  testId,
}: {
  label: string;
  selected: boolean;
  disabled?: boolean;
  onSelect: () => void;
  testId: string;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      disabled={disabled}
      aria-pressed={selected}
      data-testid={testId}
      className={cn(
        "rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
        "disabled:pointer-events-none disabled:opacity-50",
        selected
          ? "border-primary bg-primary text-primary-foreground"
          : "border-border text-muted-foreground hover:bg-accent hover:text-accent-foreground",
      )}
    >
      {label}
    </button>
  );
}

function Toggle({
  label,
  checked,
  disabled,
  onChange,
  testId,
}: {
  label: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
  testId: string;
}) {
  return (
    <label className="flex min-h-[32px] cursor-pointer items-center gap-2 px-2 text-sm text-muted-foreground">
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
        data-testid={testId}
        className="size-3.5 accent-primary"
      />
      {label}
    </label>
  );
}
