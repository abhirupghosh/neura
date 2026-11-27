"use client";

/**
 * One session in the recent-sessions list.
 *
 * Deliberately a *pure* presentational component: it takes plain data and
 * mounts no hooks, so a fixture page can render synthetic rows through the
 * exact production markup without a network layer or an SWR provider.
 * Everything that fetches (the subagent children) lives in `sessions-list`.
 */

import { Fragment, type ReactNode } from "react";
import Link from "next/link";
import { ChevronRight, TriangleAlert } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  type TelemetryOrphanReason,
  type TelemetrySessionListRow,
  type TelemetrySessionOutcome,
} from "@/lib/api/telemetry";
import { formatRelative } from "@/lib/format-relative";
import { cn } from "@/lib/utils";

import { kindLabel, sessionHref, ToolBadge } from "./session-chrome";
import { sessionDisplayTitle, sessionRepoLabel } from "./session-title";

const OUTCOME_LABEL: Record<TelemetrySessionOutcome, string> = {
  active: "Active",
  interrupted: "Interrupted",
  stuck: "Stuck",
  ended: "Ended",
};

// No "Completed": the event stream records that a session stopped, never
// that it succeeded. Claiming success we cannot observe is the whole reason
// this vocabulary is fixed here rather than improvised per surface.
/** `owner/repo#123` — the shape the daemon records in `github_issue`. */
const ISSUE_REF = /^([^/\s]+)\/([^#\s]+)#(\d+)$/;

export function formatDuration(durationSec: number | null | undefined): string | null {
  if (durationSec == null || !Number.isFinite(durationSec) || durationSec < 0) return null;
  // Floor, not round: rounding made "<1m" unreachable above 30s and printed
  // "1m" for a 45-second session. Elapsed time reads as completed units.
  const minutes = Math.floor(durationSec / 60);
  if (minutes < 1) return "<1m";
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  // An exact hour reads as "1h", not "1h 0m": the zero carries no information
  // and costs three characters in the row's tightest line.
  return rest === 0 ? `${hours}h` : `${hours}h ${rest}m`;
}

function OutcomePill({
  outcome,
  className,
}: {
  outcome: TelemetrySessionOutcome;
  className?: string;
}) {
  const variant =
    outcome === "active"
      ? "status-live"
      : outcome === "stuck"
        ? "surface-warning"
        : "outline-strong";
  return (
    <Badge
      variant={variant}
      size="status"
      className={className}
      data-testid="session-row-outcome"
    >
      {OUTCOME_LABEL[outcome]}
    </Badge>
  );
}

function IssueChip({ issue }: { issue: string }) {
  const match = ISSUE_REF.exec(issue);
  if (!match) {
    // Unparseable refs still carry information; show them, just not as a link.
    return (
      <span className="font-mono text-xs text-foreground/80" data-testid="session-row-issue">
        {issue}
      </span>
    );
  }
  const [, owner, repo, number] = match;
  return (
    <a
      // GitHub redirects /issues/<n> to /pull/<n> when the number is a PR, so
      // one URL shape covers both without a second lookup.
      href={`https://github.com/${owner}/${repo}/issues/${number}`}
      target="_blank"
      rel="noopener noreferrer"
      title={issue}
      className="relative z-10 font-mono text-xs text-foreground/80 underline-offset-2 hover:text-foreground hover:underline"
      data-testid="session-row-issue"
    >
      #{number}
    </a>
  );
}

/**
 * "N blocked", not "N errors": the counters behind it are hook blocks and
 * tool denials — the harness refusing an action — plus a detected stuck loop.
 * None of those is an exception trace.
 *
 * Rendered as *text with an icon*, not a pill. A pill is the row's vocabulary
 * for status (how the session ended); this is a signal (something happened
 * inside it). They used to wear the identical `surface-warning` skin, which
 * put a `Stuck` outcome and a `3 blocked` counter side by side as two
 * indistinguishable yellow chips. The pill shape now owns that colour alone.
 */
function BlockedSignal({
  errorCount,
  stuck,
}: {
  errorCount: number;
  stuck: boolean;
}) {
  if (errorCount <= 0 && !stuck) return null;
  const breakdown = stuck
    ? `${errorCount} hook block(s) + tool denial(s); stuck loop detected`
    : `${errorCount} hook block(s) + tool denial(s)`;
  return (
    <span
      className="inline-flex shrink-0 items-center gap-1 text-3xs text-foreground/80"
      title={breakdown}
      data-testid="session-row-blocked"
    >
      <TriangleAlert aria-hidden className="size-3" />
      {errorCount > 0 ? `${errorCount} blocked` : "stuck loop"}
    </span>
  );
}

/**
 * The fields a child row inherits from the row it hangs under. A subagent
 * always runs in its parent's checkout, and almost always on its parent's
 * tool, so repeating either on every child is fifteen restatements of one
 * fact. Optional: a caller that has not wired it yet (or a fixture rendering
 * an orphaned child) keeps today's fully-populated row.
 */
type SessionRowParent = Pick<
  TelemetrySessionListRow,
  "tool" | "repo_matched" | "repo_full_name" | "repo_owner" | "repo_name" | "branch" | "cwd"
>;

export interface SessionRowProps {
  session: TelemetrySessionListRow;
  /** 0 for a top-level row, 1 for a subagent run folded under its parent. */
  depth?: number;
  /** The row this one hangs under; lets the child drop inherited fields. */
  parent?: SessionRowParent;
  /**
   * Where the child count goes: the session's own page, opened on its child
   * list. The transcripts list sets this, because an agent run is reached
   * from its parent's page and never disclosed in the list. Wins over
   * `onToggleChildren`.
   */
  childrenHref?: string;
  /** Inline disclosure, for a surface that renders the children itself. */
  onToggleChildren?: () => void;
  expanded?: boolean;
  /**
   * Name whose session this is. Set by team-scoped lists, where rows from
   * several people interleave; a child row inherits its parent's owner and
   * never needs it.
   */
  showOwner?: boolean;
}

/** The row's words for why an agent run has no parent page to live on. */
export const ORPHAN_LABEL: Record<TelemetryOrphanReason, string> = {
  parent_not_captured: "parent not captured",
  automated: "automated",
};

export const ORPHAN_TITLE: Record<TelemetryOrphanReason, string> = {
  parent_not_captured:
    "An agent launched this run, but the session that launched it was never uploaded, so it has no parent page.",
  automated:
    "A program or an agent started this run (codex exec, Codex launched by Claude Code, a Codex guardian or review), and it names no session that launched it.",
};

export function SessionRow({
  session,
  depth = 0,
  parent,
  childrenHref,
  onToggleChildren,
  expanded = false,
  showOwner = false,
}: SessionRowProps) {
  const { title, harness, fromDigest, prompt } = sessionDisplayTitle(session);
  const repoLabel = sessionRepoLabel(session);
  const duration = formatDuration(session.duration_sec);
  const lastEventAt = session.last_event_at ? new Date(session.last_event_at) : null;
  const childCount = session.child_count ?? 0;
  const errorCount = session.error_count ?? 0;
  const shortId = session.external_session_id.slice(0, 12);
  // The kind token is noise on a human root ("human" tells the reader
  // nothing they cannot see) but load-bearing on a child row.
  const showKind = Boolean(session.kind) && session.kind !== "human_root";
  // Inherited from the parent → already on screen one line up. Compared on
  // the rendered *label*, not the raw fields: a child recorded by cwd and a
  // parent recorded by `repo_full_name` can still print the same string.
  const showTool = Boolean(session.tool);
  const showRepo = !parent || repoLabel !== sessionRepoLabel(parent);

  // Everything the row is allowed to clip, in one reachable place. The repo
  // line is included only when this row actually renders it — a child that
  // inherited its parent's repo would otherwise advertise a label it never
  // showed.
  const titleTooltip = [
    title || "(no prompt captured)",
    // Under a digest title, what the person actually typed.
    fromDigest && prompt ? `Prompt: ${prompt}` : null,
    showRepo ? repoLabel : null,
    shortId,
  ]
    .filter(Boolean)
    .join("\n");

  // The dot-run on line 2, ranked time-first and built as a list rather than a
  // string of conditional `<>· …</>` pairs: a separator lives *between* two
  // present tokens, so no combination of null duration / turn_count /
  // last_event_at can leave one leading or dangling.
  const metaTokens: { key: string; node: ReactNode }[] = [];
  if (showOwner && session.owner_name) {
    metaTokens.push({
      key: "owner",
      node: (
        <span className="font-medium text-foreground/80" data-testid="session-row-owner">
          {session.owner_name}
        </span>
      ),
    });
  }
  if (lastEventAt) {
    metaTokens.push({
      key: "when",
      node: (
        <span className="tabular-nums" title={lastEventAt.toLocaleString()}>
          {formatRelative(lastEventAt)}
        </span>
      ),
    });
  }
  if (duration) {
    metaTokens.push({ key: "duration", node: <span>{duration}</span> });
  }
  if (session.turn_count != null) {
    metaTokens.push({
      key: "turns",
      node: (
        <span>
          {session.turn_count} turn{session.turn_count === 1 ? "" : "s"}
        </span>
      ),
    });
  }

  return (
    <div
      className={cn(
        // A child is not a peer of the thing it hangs under. Card chrome said
        // it was: fifteen subagent runs read as fifteen unrelated sessions and
        // cost ~720px. One shared left rule and a tighter box say "these
        // belong to the row above" in a fraction of the height. `relative`
        // survives both branches — the title's stretched `after:inset-0` link
        // is positioned against it.
        //
        // `py-1` (not `py-1.5`) is load-bearing arithmetic, not taste: a child
        // is 4 + 20 (line 1) + 2 (`mt-0.5`) + 16 (line 2) + 4 = 46px, so the
        // capped family costs 5 x 46 + 28 ("Show N more") = 258px — inside the
        // 260px budget the round-2 critique set for a 15-child family. At
        // `py-1.5`/`mt-1` the same family was 288px and blew it. 46px still
        // clears the 44px minimum pointer target, which is the floor here.
        depth > 0
          ? "relative ml-6 rounded-none border-0 border-l-2 border-l-foreground/70 bg-transparent py-1 pl-3 transition-colors hover:bg-accent/40"
          : cn(
              "relative rounded-lg border border-foreground/70 bg-card p-3 transition-colors hover:bg-accent/50",
              expanded && "rounded-b-none border-b-0",
            ),
      )}
      data-testid="transcripts-session-row"
      data-depth={depth}
    >
      {/* Line 1 is the identity line and nothing else: what ran, what it was
          asked, how it ended. Every other signal was demoted to line 2 in A1
          because the title was the only flexible element here, so at 768 it
          was the only thing that gave up width. */}
      <div
        className={cn(
          "min-w-0 items-start gap-x-2",
          // A child title wraps inside its own column. A flex row let a long
          // role push the title into the outcome badge, and the wrapped lines
          // started at different left edges.
          depth > 0 && showKind
            ? "grid grid-cols-[1.25rem_auto_minmax(0,1fr)] md:grid-cols-[1.25rem_auto_minmax(0,1fr)_auto]"
            : "flex gap-2 max-md:flex-wrap md:items-center",
        )}
        data-testid="session-row-primary"
      >
        {depth > 0 && showKind ? (
          <span className="flex h-5 w-5 items-center justify-center">
            {showTool ? <ToolBadge tool={session.tool} /> : null}
          </span>
        ) : (
          showTool && <ToolBadge tool={session.tool} />
        )}
        {showKind && (
          // Text, not a badge: two pills before the title was one pill too
          // many, and the badge printed the literal word "subagent" — which
          // the indent already says. The nick is what actually tells two
          // sibling subagents apart, so it wins the slot when present.
          <span
            className={cn(
              "font-mono text-xs whitespace-nowrap text-foreground/80",
              depth > 0 ? "min-w-0 max-md:max-w-[7.5rem] max-md:truncate" : "shrink-0",
            )}
            title={session.nick ?? kindLabel(session.kind)}
            data-testid="session-row-kind"
          >
            {session.nick ?? kindLabel(session.kind)}
            {/* Punctuation, not content — split out of the readable text for
                the same reason the line-2 separators are, or a reader with
                punctuation verbosity on hears "explore middle dot Fix the …"
                once per child row. */}
            <span aria-hidden> ·</span>
          </span>
        )}
        {/* Stretched link: the ::after pseudo-element covers the whole row, so
            the row stays one click target while real interactive children
            (issue chip, disclosure) sit above it on z-10. */}
        <Link
          href={sessionHref(session)}
          className={cn(
            "min-w-0 flex-1 text-sm font-medium text-foreground after:absolute after:inset-0",
            // Phone: a flow root so the floated pill is contained and the
            // lines under it use the full title width. Desktop clamps instead.
            "max-md:flow-root",
            depth > 0 ? "md:line-clamp-2" : "md:line-clamp-3",
          )}
          // Carries the untruncated title, the repo label line 2 may have
          // clipped, and the short session id — so all three stay recoverable
          // without spending a column of the row on any of them. This is the
          // only tooltip on the row a pointer can actually reach: the
          // `after:inset-0` pseudo-element below covers every other token.
          title={titleTooltip}
          data-testid="transcripts-session-link"
        >
          {session.outcome ? (
            // First line shares the row with the pill. Later lines run under
            // it. The desktop copy stays in the trailing column below.
            <span className="float-right ml-2 md:hidden">
              <OutcomePill outcome={session.outcome} />
            </span>
          ) : null}
          {title || (
            <span className="font-normal italic text-muted-foreground">
              (no prompt captured)
            </span>
          )}
        </Link>
        {session.outcome && depth === 0 ? (
          <OutcomePill outcome={session.outcome} className="max-md:hidden" />
        ) : null}
        {session.outcome && depth > 0 ? (
          <span className="justify-self-end max-md:hidden">
            <OutcomePill outcome={session.outcome} />
          </span>
        ) : null}
      </div>

      {/* Line 2, ranked: when it last moved → how long → how much work → the
          provenance/health chips → where, last and the only truncating
          element → the disclosure, alone in its trailing slot. */}
      <div
        className={cn(
          "flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-foreground/80",
          // 2px inside a family, 4px on a root: see the height arithmetic on
          // the row wrapper above. The left rule already binds a child's two
          // lines together, so the gap does less work there than on a card.
          // On a phone the title starts after the icon column. The times
          // follow that same edge instead of the card's padding.
          depth > 0 ? "mt-0.5 pl-7" : "mt-1",
        )}
        data-testid="session-row-meta"
      >
        {metaTokens.map((token, index) => (
          <Fragment key={token.key}>
            {index > 0 && <span aria-hidden>·</span>}
            {token.node}
          </Fragment>
        ))}
        {harness && (
          <>
            {metaTokens.length > 0 ? <span aria-hidden>·</span> : null}
            <span
              className="shrink-0"
              title="Relayed through an agent harness — the wrapper frame was stripped from this title."
              data-testid="session-row-harness"
            >
              harness
            </span>
          </>
        )}
        {session.orphan_reason && (
          // Text, like `harness`: provenance, not a status. It marks a row
          // that is only here because no parent page exists to hold it.
          <span
            className="shrink-0"
            title={ORPHAN_TITLE[session.orphan_reason]}
            data-testid="session-row-orphan"
            data-orphan-reason={session.orphan_reason}
          >
            {ORPHAN_LABEL[session.orphan_reason]}
          </span>
        )}
        {session.github_issue && <IssueChip issue={session.github_issue} />}
        <BlockedSignal errorCount={errorCount} stuck={Boolean(session.stuck)} />
        {showRepo && (
          // `flex-1`, not bare `min-w-0`: line 2 wraps, and a flex item that
          // is only allowed to shrink to its content still prefers a fresh
          // line to a narrower box — which is why this label measured
          // `scrollWidth === clientWidth` at every width and pushed the row
          // from 66px to 90px at 768 instead of clipping. With `flex-1
          // min-w-0` its min-content contribution is zero, so it is the one
          // field that gives up width, exactly as the critique ranked it.
          //
          // No `title` of its own: the stretched `after:inset-0` link covers
          // line 2, so a pointer hovering this span hit-tests onto the link
          // and a tooltip here would never fire (`elementFromPoint` at its
          // centre returns the link). The recovery path for a clipped label is
          // the one tooltip the pointer can reach — the row link's, which now
          // carries this exact string (see `titleTooltip`).
          <span
            className={cn(
              "min-w-0 flex-1 truncate max-md:overflow-visible max-md:whitespace-normal",
              depth > 0 ? "max-md:basis-full" : "basis-full",
            )}
            data-testid="session-row-repo"
          >
            {repoLabel.includes("#") ? (
              <>
                {repoLabel.slice(0, repoLabel.lastIndexOf("#"))}
                <wbr />
                {repoLabel.slice(repoLabel.lastIndexOf("#"))}
              </>
            ) : (
              repoLabel
            )}
          </span>
        )}
        {/* The count is worth showing at any depth; the *control* is only
            honest where a handler exists to move it. A row rendered without
            `onToggleChildren` (a depth-1 child, today) used to get a
            fully-styled button with `aria-expanded="false"` and an undefined
            `onClick`: a screen reader announced a disclosure that never
            opened and a pointer user clicked it forever. */}
        {childCount > 0 && (
          // `ml-auto shrink-0` keeps the disclosure whole: it wraps as one
          // unit to the end of the line instead of trailing a separator that
          // the control then abandons on the row above.
          <div className="ml-auto w-full shrink-0 md:w-auto">
            {childrenHref ? (
              // A link above the row's stretched link (`z-10`), to the page
              // that holds the children: they are not rows of this list.
              <Link
                href={childrenHref}
                className="relative z-10 inline-flex min-h-8 w-full items-center gap-1 rounded-md border border-foreground/70 px-2 text-sm hover:bg-accent hover:text-accent-foreground max-md:min-h-11 md:w-auto"
                data-testid="session-row-children-link"
              >
                {childCount} subagent run{childCount === 1 ? "" : "s"}
                <ChevronRight className="size-3" aria-hidden />
              </Link>
            ) : onToggleChildren ? (
              <button
                type="button"
                onClick={onToggleChildren}
                aria-expanded={expanded}
                className="relative z-10 inline-flex min-h-8 w-full items-center gap-1 rounded-md border border-foreground/70 px-2 text-sm hover:bg-accent hover:text-accent-foreground max-md:min-h-11 md:w-auto"
                data-testid="session-row-children-toggle"
              >
                <ChevronRight
                  className={cn("size-3 transition-transform", expanded && "rotate-90")}
                  aria-hidden
                />
                {childCount} subagent run{childCount === 1 ? "" : "s"}
              </button>
            ) : (
              <span data-testid="session-row-children-count">
                {childCount} subagent run{childCount === 1 ? "" : "s"}
              </span>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
