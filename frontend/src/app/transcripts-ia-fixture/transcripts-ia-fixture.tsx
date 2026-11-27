"use client";

/**
 * Deterministic fixture for the Project 031 recent-sessions IA.
 *
 * Storybook is not configured in this repo, and `/transcripts` needs a logged
 * in session plus a populated telemetry database before it renders anything at
 * all — which makes the one thing this workstream changes (what a session row
 * looks like, and how the list is grouped and filtered) the one thing nobody
 * can see. This route renders the *real* `SessionRow`, `SessionFacets` and
 * `groupSessionsByDate` against synthetic data, so Playwright can screenshot
 * every state at every breakpoint with no network and no auth.
 *
 * That is also why those three are hook-free: everything here is props.
 *
 * Dark mode in this app is the `.dark` CLASS variant (see `globals.css`:
 * `@custom-variant dark (&:where(.dark, .dark *))`), so `?theme=dark` toggles a
 * class rather than a media query — `emulateMedia({ colorScheme })` does
 * nothing here.
 *
 * The class has to go on `<html>`, not on a wrapper `<div>`. Tailwind v4's
 * `@theme` block bridges the raw tokens as `--color-background: var(--background)`
 * and emits that on `:root`, where it is *substituted* against the light
 * `--background` and then inherited as a finished colour. Redefining
 * `--background` further down the tree therefore changes nothing a `bg-*`
 * utility reads. `layout.tsx`'s own theme script toggles `documentElement` for
 * the same reason; this mirrors it.
 *
 * The skeleton / empty / filtered-empty / error blocks below — and the date
 * heading, the family container and the "Show N more" row in the list itself —
 * are copies of the markup in `sessions-list.tsx` and `transcripts/page.tsx`,
 * where those states are module-private. They are copied rather than exported
 * because this file does not own those modules; if the originals change,
 * re-sync them here. A fixture that has drifted from the thing it mirrors is
 * worse than no fixture: it makes a screenshot of a layout nobody ships.
 */

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Activity, MessageSquareText } from "lucide-react";

import { Button } from "@/components/ui/button";
import { SearchField } from "@/components/ui/search-field";
import {
  UNATTRIBUTED_REPO_KEY,
  type TelemetryRepo,
  type TelemetrySessionListRow,
} from "@/lib/api/telemetry";

import { groupSessionsByDate } from "../(dashboard)/transcripts/_components/session-grouping";
import {
  defaultSessionFacets,
  SessionFacets,
  type SessionFacetValue,
} from "../(dashboard)/transcripts/_components/session-facets";
import { SessionRow } from "../(dashboard)/transcripts/_components/session-row";

const MINUTE_MS = 60 * 1000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;

const INSTALL_DOC_URL =
  "https://github.com/abhirupghosh/code-telemetry/blob/main/docs/install-mac.md";

/**
 * The 15-child family rendered *collapsed* on load. It carries a real child
 * list all the same: production's disclosure always opens onto either rows or
 * the "No subagent runs recorded." branch, never onto nothing, and a fixture
 * whose chevron rotates into a blank gap is screenshotting a state the app
 * cannot reach.
 */
const COLLAPSED_PARENT_ID = "row-parent-collapsed";

/** The row whose fifteen children are rendered expanded on load. */
const EXPANDED_PARENT_ID = "row-parent-expanded";

/** A second expanded family, three children deep. */
const SMALL_PARENT_ID = "row-parent-small";

/**
 * Mirrors `INLINE_CHILD_CAP` in `sessions-list.tsx`. The whole point of the
 * cap is that an unbounded 15-child family pushes the rest of the day below
 * the fold, so a fixture that renders all fifteen is screenshotting the bug
 * the cap exists to fix.
 */
const INLINE_CHILD_CAP = 5;

// ---------------------------------------------------------------------------
// Synthetic data
// ---------------------------------------------------------------------------

/**
 * Timestamps are offsets from a single `now` captured at mount, so the date
 * buckets ("Today" / "Yesterday" / …) and the relative times inside each row
 * agree with each other whatever day the screenshots are taken.
 */
function row(
  now: Date,
  overrides: Partial<TelemetrySessionListRow> & Pick<TelemetrySessionListRow, "id">,
): TelemetrySessionListRow {
  return {
    tool: "claude",
    external_session_id: `${overrides.id}-0f3a91c47b2e5d68`,
    started_at: new Date(now.getTime() - 2 * HOUR_MS).toISOString(),
    last_event_at: new Date(now.getTime() - 30 * MINUTE_MS).toISOString(),
    cwd: "/home/abhirup/data/code/neura",
    repo_owner: "abhirupghosh",
    repo_name: "neura",
    repo_full_name: "abhirupghosh/neura",
    repo_matched: true,
    branch: "main",
    kind: "human_root",
    first_prompt_preview: "Untitled session",
    duration_sec: 1_800,
    turn_count: 24,
    tool_call_count: 61,
    error_count: 0,
    stuck: false,
    child_count: 0,
    outcome: "ended",
    ...overrides,
  };
}

function buildRows(now: Date): TelemetrySessionListRow[] {
  return [
    // Harness-relayed title with a bracketed prefix + a 15-child parent,
    // collapsed.
    row(now, {
      id: COLLAPSED_PARENT_ID,
      first_prompt_preview:
        "[Workflow harness — user request] can you parallelize more? use a fable subagent to actually critique the UI screens in the transcript and create guided feedback for opus subagents to later implement after driving the UI",
      branch: "feat/transcripts-information-architecture",
      last_event_at: new Date(now.getTime() - 6 * MINUTE_MS).toISOString(),
      duration_sec: 7_380,
      turn_count: 118,
      child_count: 15,
      outcome: "active",
    }),
    // Same shape, rendered expanded, so the disclosure reads in both states
    // in one screenshot.
    row(now, {
      id: EXPANDED_PARENT_ID,
      first_prompt_preview:
        "[Workflow harness — computed task] implement lane A of the transcripts information architecture workstream",
      branch: "feat/transcripts-information-architecture",
      last_event_at: new Date(now.getTime() - 41 * MINUTE_MS).toISOString(),
      duration_sec: 5_040,
      turn_count: 96,
      child_count: 15,
      outcome: "active",
    }),
    // A small family, also expanded. Three children next to fifteen is what
    // makes the cost of the big one legible — without it the disclosure looks
    // uniformly expensive.
    row(now, {
      id: SMALL_PARENT_ID,
      first_prompt_preview:
        "Audit the graph-branch fallback and report which branches never resolve",
      branch: "chore/graph-branch-audit",
      last_event_at: new Date(now.getTime() - 95 * MINUTE_MS).toISOString(),
      duration_sec: 1_500,
      turn_count: 31,
      child_count: 3,
      outcome: "ended",
    }),
    // An interrupted Codex run carrying a GitHub issue reference. Title is the
    // middle of the three length regimes (~140 chars): long enough to truncate
    // at 768, short enough to survive at 1280 — which is the only way a
    // screenshot shows that the breakpoint, not the title, is doing the work.
    row(now, {
      id: "row-interrupted",
      tool: "codex",
      first_prompt_preview:
        "Fix the flaky telemetry ingest test that fails only when the Timescale fixture is cold, then add a warm-up step so CI stops re-running it",
      branch: "fix/telemetry-ingest-flake",
      last_event_at: new Date(now.getTime() - 3 * HOUR_MS).toISOString(),
      duration_sec: 420,
      turn_count: 9,
      github_issue: "abhirupghosh/neura#291",
      outcome: "interrupted",
    }),
    // Stuck, with hook blocks / tool denials behind the badge.
    row(now, {
      id: "row-stuck",
      tool: "grok",
      first_prompt_preview:
        "Rename every call site of derive_session_outcome and keep the CHECK constraint in sync",
      branch: "chore/outcome-rename",
      last_event_at: new Date(now.getTime() - 5 * HOUR_MS).toISOString(),
      duration_sec: 9_120,
      turn_count: 204,
      error_count: 4,
      stuck: true,
      outcome: "stuck",
    }),
    // The longest of the three regimes (~280 chars): truncates at every width,
    // and carries the issue chip it must not collide with.
    row(now, {
      id: "row-long-title",
      first_prompt_preview:
        "Walk the entire design-system matview chain from section_tree_jsonb through screen_full and page_full, confirm every nested_sections alias still reconciles with child_sections after the 0.3.0 cut, then write the findings up as an ADR with a migration plan for the 0.4.0 agent-context columns",
      last_event_at: new Date(now.getTime() - 9 * HOUR_MS).toISOString(),
      duration_sec: 12_600,
      turn_count: 311,
      github_issue: "abhirupghosh/neura#642",
      outcome: "ended",
    }),
    // No repo attribution at all: the row falls back to the cwd basename.
    // Shortest of the three regimes (~30 chars) — it leaves the title line
    // visibly half empty, which is what proves the truncation on the other two
    // is the line running out of room rather than the row clipping everything.
    row(now, {
      id: "row-unattributed",
      tool: "codex",
      first_prompt_preview: "Sketch a Modal sandbox runner",
      cwd: "/home/abhirup/scratch/prototypes/telemetry-spike",
      repo_owner: null,
      repo_name: null,
      repo_full_name: null,
      repo_matched: false,
      branch: null,
      last_event_at: new Date(now.getTime() - 26 * HOUR_MS).toISOString(),
      duration_sec: 240,
      turn_count: 4,
      outcome: "ended",
    }),
    // A detected stuck loop with no hook blocks behind it — the badge reads
    // "stuck loop", not "0 blocked".
    row(now, {
      id: "row-stuck-loop-only",
      first_prompt_preview:
        "Keep retrying the Alembic upgrade until the telemetry tree stops complaining",
      branch: "chore/telemetry-migrations",
      last_event_at: new Date(now.getTime() - 3 * DAY_MS).toISOString(),
      duration_sec: 3_600,
      turn_count: 57,
      error_count: 0,
      stuck: true,
      outcome: "stuck",
    }),
    // Nothing captured for the first prompt — the row still has to read.
    row(now, {
      id: "row-no-prompt",
      first_prompt_preview: null,
      branch: null,
      last_event_at: new Date(now.getTime() - 20 * DAY_MS).toISOString(),
      duration_sec: 45,
      turn_count: 1,
      outcome: "ended",
    }),
  ];
}

/**
 * Child titles at three lengths in one family: short enough to leave the line
 * half empty, ordinary, and long enough that it must truncate. A family where
 * every title is the same length proves nothing about truncation.
 */
function childTitle(nick: string, index: number): string {
  if (index === 0) return "Read the brief";
  if (index === 4) {
    return "Re-run the whole backend test suite against a cold Timescale fixture, capture the three tests that only fail on the first run, and attach the timings";
  }
  return `Lane item ${index + 1} — ${nick} pass over the recent-sessions list`;
}

/**
 * Children for a 15-child parent. Exactly as many as the parent's
 * `child_count` claims: a disclosure that says "15 subagent runs" and opens
 * onto four is a fixture that hides the real cost of expanding — which is that
 * one expanded family pushes the whole rest of the day off-screen.
 *
 * `parentId` keys both the ids and `parent_external_id`, so the two 15-child
 * families on the page are genuine peers rather than the same rows rendered
 * twice.
 */
function buildChildren(now: Date, parentId: string): TelemetrySessionListRow[] {
  const nicks = [
    "explore",
    "backend",
    "database",
    "frontend",
    "backend-testing",
    "frontend-testing",
    "e2e-testing",
    "infrastructure",
    "ui-critic-ia",
    "ui-critic-session",
    "ui-critic-conversation",
    "graph-branch-audit",
    "pre-pr-reviewer",
    "linear-manager",
    "docs",
  ];
  return nicks.map((nick, index) =>
    row(now, {
      id: `${parentId}-child-${nick}`,
      kind: "spawned_subagent",
      nick,
      // Not every child runs the parent's tool — a Claude root routinely hands
      // a lane to Codex. The row has to survive two different tool badges in
      // one family.
      tool: index === 1 ? "codex" : "claude",
      parent_external_id: `${parentId}-0f3a91c47b2e5d68`,
      first_prompt_preview: childTitle(nick, index),
      branch: "feat/transcripts-information-architecture",
      last_event_at: new Date(now.getTime() - (50 + index * 3) * MINUTE_MS).toISOString(),
      duration_sec: 600 + index * 420,
      turn_count: index === 0 ? 1 : 12 + index * 7,
      error_count: index === 8 ? 2 : 0,
      outcome: index === 0 ? "active" : "ended",
      child_count: 0,
    }),
  );
}

/** The three children under {@link SMALL_PARENT_ID}. */
function buildSmallFamily(now: Date): TelemetrySessionListRow[] {
  return ["audit", "verify", "report"].map((nick, index) =>
    row(now, {
      id: `row-small-child-${nick}`,
      kind: "spawned_subagent",
      nick,
      parent_external_id: `${SMALL_PARENT_ID}-0f3a91c47b2e5d68`,
      first_prompt_preview: `${nick} pass over the graph-branch fallback`,
      branch: "chore/graph-branch-audit",
      last_event_at: new Date(now.getTime() - (100 + index * 4) * MINUTE_MS).toISOString(),
      duration_sec: 300 + index * 180,
      turn_count: 6 + index * 3,
      outcome: "ended",
      child_count: 0,
    }),
  );
}

const REPOS: TelemetryRepo[] = [
  {
    repo_key: "neura",
    session_count: 142,
    last_event_at: null,
    tools: ["claude", "codex"],
    repo_full_name: "abhirupghosh/neura",
    repo_owner: "abhirupghosh",
    matched: true,
    ambiguous: false,
  },
  {
    repo_key: "neura-frontend",
    session_count: 37,
    last_event_at: null,
    tools: ["claude"],
    repo_full_name: "abhirupghosh/neura-frontend",
    repo_owner: "abhirupghosh",
    matched: true,
    ambiguous: false,
  },
  {
    repo_key: "agent-skills",
    session_count: 11,
    last_event_at: null,
    tools: ["codex"],
    repo_full_name: "abhirupghosh/agent-skills",
    repo_owner: "abhirupghosh",
    matched: true,
    ambiguous: false,
  },
  {
    repo_key: "telemetry-spike",
    session_count: 3,
    last_event_at: null,
    tools: ["codex"],
    repo_full_name: null,
    repo_owner: null,
    matched: false,
    ambiguous: false,
  },
  {
    repo_key: "design-system",
    session_count: 2,
    last_event_at: null,
    tools: ["claude"],
    repo_full_name: null,
    repo_owner: null,
    matched: true,
    ambiguous: true,
  },
  {
    repo_key: UNATTRIBUTED_REPO_KEY,
    session_count: 6,
    last_event_at: null,
    tools: ["grok"],
    repo_full_name: null,
    repo_owner: null,
    matched: false,
    ambiguous: false,
  },
];

// ---------------------------------------------------------------------------
// Fixture
// ---------------------------------------------------------------------------

export function TranscriptsIaFixture() {
  const params = useSearchParams();
  const dark = params.get("theme") === "dark";

  // See the module note: the class has to land on `<html>` for the `@theme`
  // bridge to resolve the dark token values. Restored on unmount so navigating
  // away from the fixture doesn't leave the rest of the app re-themed.
  useEffect(() => {
    const root = document.documentElement;
    const had = root.classList.contains("dark");
    root.classList.toggle("dark", dark);
    return () => {
      root.classList.toggle("dark", had);
    };
  }, [dark]);

  // One `now` for the whole render: buckets and relative times must agree.
  const now = useMemo(() => new Date(), []);
  const rows = useMemo(() => buildRows(now), [now]);
  const childrenByParent = useMemo<Record<string, TelemetrySessionListRow[]>>(
    () => ({
      [COLLAPSED_PARENT_ID]: buildChildren(now, COLLAPSED_PARENT_ID),
      [EXPANDED_PARENT_ID]: buildChildren(now, EXPANDED_PARENT_ID),
      [SMALL_PARENT_ID]: buildSmallFamily(now),
    }),
    [now],
  );
  const groups = useMemo(() => groupSessionsByDate(rows, now), [rows, now]);

  const [facets, setFacets] = useState<SessionFacetValue>(() =>
    defaultSessionFacets(now),
  );
  const [expanded, setExpanded] = useState<Record<string, boolean>>({
    [EXPANDED_PARENT_ID]: true,
  });

  return (
    <div
      className="min-h-screen bg-background text-foreground"
      data-testid="transcripts-ia-fixture"
      data-theme={dark ? "dark" : "light"}
    >
      <div className="mx-auto flex max-w-6xl flex-col gap-10 p-6">
        <Section
          caption="Recent sessions, facet rail and date-grouped list"
          note="Real SessionRow / SessionFacets / groupSessionsByDate, synthetic rows."
          quiet
        >
          <div className="flex flex-col gap-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h1 className="font-heading text-h3 text-foreground">Sessions</h1>
                <p className="text-sm text-muted-foreground">
                  Your recent coding sessions from Claude Code, Codex, and Grok.
                </p>
              </div>
              <Link
                href="/transcripts/all"
                className="inline-flex h-11 shrink-0 items-center justify-center rounded-md border border-foreground/70 px-3 text-sm font-medium text-foreground md:h-9"
              >
                Open as table
              </Link>
            </div>

            <div className="flex flex-wrap items-center gap-2" role="search">
              <SearchField
                aria-label="Search sessions and messages…"
                placeholder="Search sessions and messages…"
                value=""
                onValueChange={() => {}}
                variant="contrast"
                className="w-full max-md:h-11"
                type="search"
              />
            </div>

            <div className="grid gap-4 lg:grid-cols-[240px_minmax(0,1fr)]">
              <SessionFacets
                repos={REPOS}
                value={facets}
                onChange={setFacets}
                scope="mine"
                className="lg:border-r lg:pr-4"
              />
              {/* The list column, tagged so the fold budget in
                  `e2e/transcripts-ia.spec.ts` can be measured from the top of
                  the list rather than the top of this gallery page. */}
              <div className="min-w-0" data-testid="transcripts-ia-fixture-list">
                {groups.map((group) => (
                  <div key={group.bucket} className="mt-6 first:mt-0">
                    <div
                      className="mb-5 flex items-baseline gap-2 border-b border-foreground/40 pb-2 text-2xs font-medium uppercase tracking-wide text-muted-foreground"
                      data-testid="sessions-date-heading"
                    >
                      {group.bucket}
                      <span className="font-normal text-muted-foreground">
                        <span aria-hidden>·</span> {group.sessions.length}
                      </span>
                    </div>
                    <div className="space-y-4">
                      {group.sessions.map((session) => (
                        <div key={session.id} className="space-y-0">
                          <SessionRow
                            session={session}
                            expanded={Boolean(expanded[session.id])}
                            onToggleChildren={() =>
                              setExpanded((prev) => ({
                                ...prev,
                                [session.id]: !prev[session.id],
                              }))
                            }
                          />
                          {expanded[session.id] && (
                            <FixtureChildren
                              parent={session}
                              rows={childrenByParent[session.id] ?? []}
                            />
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
                <div className="flex justify-center pt-3">
                  <Button variant="outline">Load more</Button>
                </div>
              </div>
            </div>
          </div>
        </Section>

        <Section caption="Loading" note="First page, no cached rows.">
          <ListSkeleton />
        </Section>

        <Section caption="Empty — no sessions at all" note="No facet is narrowing the list.">
          <EmptyState heading="No sessions yet." />
        </Section>

        <Section
          caption="Empty — nothing matches the facets"
          note="Shown instead of the install prompt once any facet is active."
        >
          <FilteredEmptyState />
        </Section>

        <Section caption="Error" note="The list fetch failed; the rail stays usable.">
          <ErrorState message="Request failed with status 503: upstream telemetry pool is draining" />
        </Section>
      </div>
    </div>
  );
}

/**
 * Mirror of `SubagentChildren` in `sessions-list.tsx`, minus the fetch: the
 * fixture has no network, so the children arrive as props and only the
 * `INLINE_CHILD_CAP` / "Show N more" policy is reproduced. The cap and the
 * button markup are the part under review, so they are copied verbatim.
 */
function FixtureChildren({
  parent,
  rows,
}: {
  parent: TelemetrySessionListRow;
  rows: TelemetrySessionListRow[];
}) {
  const [showAll, setShowAll] = useState(false);
  // Mirrors `SubagentChildren`'s empty branch. No fixture row reaches it today
  // (every parent with a `child_count` has a child list), but the mirror is
  // the point: the day someone adds a childless parent here, the fixture shows
  // what production shows instead of an empty box.
  if (rows.length === 0) {
    return (
      <div className="pl-6 text-xs text-muted-foreground" data-testid="session-children-empty">
        No subagent runs recorded.
      </div>
    );
  }
  const visible = showAll ? rows : rows.slice(0, INLINE_CHILD_CAP);
  const hidden = rows.length - visible.length;
  return (
    // Continues the parent card. The parent drops its bottom edge when open.
    <div
      className="overflow-hidden rounded-b-lg border-x border-b border-foreground/70 bg-card pr-3"
      data-testid="session-children"
    >
      {visible.map((node) => (
        <SessionRow key={node.id} session={node} depth={1} parent={parent} />
      ))}
      {hidden > 0 && (
        <button
          type="button"
          onClick={() => setShowAll(true)}
          className="ml-6 block w-full border-l-2 border-l-foreground/70 py-1.5 pl-3 text-left text-xs text-muted-foreground hover:bg-accent/40 hover:underline"
          data-testid="session-children-show-more"
        >
          Show {hidden} more subagent run{hidden === 1 ? "" : "s"}
        </button>
      )}
    </div>
  );
}

function Section({
  caption,
  note,
  quiet = false,
  children,
}: {
  caption: string;
  note: string;
  quiet?: boolean;
  children: React.ReactNode;
}) {
  return (
    <section className="space-y-3">
      <div className={quiet ? "sr-only" : "border-b pb-2"}>
        <h2 className="font-mono text-overline uppercase text-muted-foreground">
          {caption}
        </h2>
        <p className="text-caption text-muted-foreground">{note}</p>
      </div>
      {children}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Copies of the module-private states in sessions-list.tsx / page.tsx
// ---------------------------------------------------------------------------

function ListSkeleton() {
  return (
    <div className="space-y-2">
      {/* Six bars, and every dimension below copied from `sessions-list.tsx`
          verbatim — the fixture is a mirror of that state, not a prettier
          version of it. A `w-56` title stub next to a `h-5` pill is a
          different silhouette from the `w-full max-w-md` bar production
          renders, and this page is the surface the design critique grades
          screenshots from. */}
      {Array.from({ length: 6 }).map((_, i) => (
        <div key={i} className="rounded-lg border p-3">
          <div className="flex items-center gap-2">
            <div className="h-5 w-14 animate-pulse rounded-full bg-muted" />
            <div className="h-5 w-full max-w-md animate-pulse rounded bg-muted" />
          </div>
          <div className="mt-1 h-4 w-56 animate-pulse rounded bg-muted" />
        </div>
      ))}
    </div>
  );
}

function EmptyState({ heading }: { heading?: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-16 text-center">
      <div className="flex size-16 items-center justify-center rounded-2xl bg-primary/10">
        <MessageSquareText className="size-8 text-primary" />
      </div>
      <h2 className="text-base font-semibold">{heading ?? "No transcripts yet"}</h2>
      <div className="max-w-sm text-sm text-muted-foreground">
        <p>
          Install the{" "}
          <code className="rounded bg-muted px-1 py-0.5 text-xs">code-telemetry</code>{" "}
          daemon on your laptop and Neura will start showing your Claude Code, Codex,
          and Grok sessions here in real time.
        </p>
        <a
          href={INSTALL_DOC_URL}
          target="_blank"
          rel="noreferrer"
          className="mt-3 inline-block text-sm font-medium text-primary underline-offset-4 hover:underline"
        >
          Install instructions →
        </a>
      </div>
    </div>
  );
}

function FilteredEmptyState() {
  return (
    <div
      className="flex flex-col items-center justify-center gap-3 py-16 text-center"
      data-testid="transcripts-filtered-empty"
    >
      <p className="text-sm font-medium">Nothing matches these filters.</p>
      <Button type="button" variant="outline" size="sm">
        Clear filters
      </Button>
    </div>
  );
}

function ErrorState({ message }: { message: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-16 text-center">
      <Activity className="size-8 text-destructive" />
      <p className="text-sm font-medium">Failed to load transcripts</p>
      {/* `line-clamp-1 break-words`, not `break-all`: a 300-char upstream
          message used to unroll into a wall of mid-word fragments and shove
          Retry off the fold. The full text stays reachable in the tooltip. */}
      <p
        className="line-clamp-1 max-w-sm break-words text-xs text-muted-foreground"
        title={message}
      >
        {message}
      </p>
      <Button type="button" variant="ghost" size="sm">
        Retry
      </Button>
    </div>
  );
}
