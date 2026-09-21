"use client";

/**
 * One session in the recent-sessions list.
 *
 * Deliberately a *pure* presentational component: it takes plain data and
 * mounts no hooks, so a fixture page can render synthetic rows through the
 * exact production markup without a network layer or an SWR provider.
 * Everything that fetches (the subagent children) lives in `sessions-list`.
 */

import Link from "next/link";
import { ChevronRight } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  type TelemetrySessionListRow,
  type TelemetrySessionOutcome,
} from "@/lib/api/telemetry";
import { formatRelative } from "@/lib/format-relative";
import { cn } from "@/lib/utils";

import { kindClassName, kindLabel, sessionHref, toolBadgeClass } from "./session-chrome";
import { sessionRepoLabel, stripHarnessPrefix } from "./session-title";

/** Indent per nesting level, in px. One level is all the list ever shows. */
const DEPTH_INDENT_PX = 24;

const OUTCOME_LABEL: Record<TelemetrySessionOutcome, string> = {
  active: "Active",
  interrupted: "Interrupted",
  stuck: "Stuck",
  ended: "Ended",
};

// No "Completed": the event stream records that a session stopped, never
// that it succeeded. Claiming success we cannot observe is the whole reason
// this vocabulary is fixed here rather than improvised per surface.
const OUTCOME_CLASS: Record<TelemetrySessionOutcome, string> = {
  active: "border-surface-success-border bg-surface-success text-surface-success-foreground",
  interrupted: "border-surface-info-border bg-surface-info text-surface-info-foreground",
  stuck: "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
  ended: "border-border bg-muted text-muted-foreground",
};

/** `owner/repo#123` — the shape the daemon records in `github_issue`. */
const ISSUE_REF = /^([^/\s]+)\/([^#\s]+)#(\d+)$/;

export function formatDuration(durationSec: number | null | undefined): string | null {
  if (durationSec == null || !Number.isFinite(durationSec) || durationSec < 0) return null;
  const minutes = Math.round(durationSec / 60);
  if (minutes < 1) return "<1m";
  if (minutes < 60) return `${minutes}m`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

function OutcomePill({ outcome }: { outcome: TelemetrySessionOutcome }) {
  return (
    <Badge
      variant="outline"
      className={cn("text-[10px]", OUTCOME_CLASS[outcome])}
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
      <span className="font-mono text-[10px] text-muted-foreground" data-testid="session-row-issue">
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
      className="relative z-10 font-mono text-[10px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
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
 */
function BlockedBadge({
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
    <Badge
      variant="outline"
      className="border-surface-warning-border bg-surface-warning text-[10px] text-surface-warning-foreground"
      title={breakdown}
      data-testid="session-row-blocked"
    >
      {errorCount > 0 ? `${errorCount} blocked` : "stuck loop"}
    </Badge>
  );
}

export interface SessionRowProps {
  session: TelemetrySessionListRow;
  /** 0 for a top-level row, 1 for a subagent run folded under its parent. */
  depth?: number;
  /** Provided only when the row owns children worth disclosing. */
  onToggleChildren?: () => void;
  expanded?: boolean;
}

export function SessionRow({
  session,
  depth = 0,
  onToggleChildren,
  expanded = false,
}: SessionRowProps) {
  const { title, harness } = stripHarnessPrefix(session.first_prompt_preview);
  const repoLabel = sessionRepoLabel(session);
  const duration = formatDuration(session.duration_sec);
  const lastEventAt = session.last_event_at ? new Date(session.last_event_at) : null;
  const childCount = session.child_count ?? 0;
  const errorCount = session.error_count ?? 0;
  const shortId = session.external_session_id.slice(0, 12);
  // The kind badge is noise on a human root ("human" tells the reader
  // nothing they cannot see) but load-bearing on a child row.
  const showKind = Boolean(session.kind) && session.kind !== "human_root";

  return (
    <div
      className={cn(
        "relative rounded-lg border p-3 transition-colors hover:bg-accent/50",
        depth > 0 && "bg-muted/30",
      )}
      style={depth > 0 ? { marginLeft: depth * DEPTH_INDENT_PX } : undefined}
      data-testid="transcripts-session-row"
      data-depth={depth}
    >
      <div className="flex min-w-0 items-center gap-2">
        <Badge
          variant="outline"
          className={cn("shrink-0 text-xs capitalize", toolBadgeClass(session.tool))}
        >
          {session.tool}
        </Badge>
        {showKind && (
          <Badge
            variant="outline"
            className={cn("shrink-0 text-[10px]", kindClassName(session.kind))}
          >
            {/* The nick rides inside the kind badge rather than taking its own
                slot: on a child row it is the only thing that tells two
                sibling subagents apart. */}
            {kindLabel(session.kind)}
            {session.nick ? ` · ${session.nick}` : ""}
          </Badge>
        )}
        {/* Stretched link: the ::after pseudo-element covers the whole row, so
            the row stays one click target while real interactive children
            (issue chip, disclosure) sit above it on z-10. */}
        <Link
          href={sessionHref(session)}
          className="min-w-0 flex-1 truncate text-sm font-medium text-foreground after:absolute after:inset-0"
          // Carries the untruncated title plus the short session id, so the id
          // stays copyable without spending a column of the row on it.
          title={`${title || "(no prompt captured)"}\n${shortId}`}
          data-testid="transcripts-session-link"
        >
          {title || <span className="text-muted-foreground">(no prompt captured)</span>}
        </Link>
        {harness && (
          <Badge
            variant="outline"
            className="shrink-0 border-border bg-muted text-[10px] text-muted-foreground"
            title="Relayed through an agent harness — the wrapper frame was stripped from this title."
            data-testid="session-row-harness"
          >
            harness
          </Badge>
        )}
        <div className="flex shrink-0 items-center gap-1.5">
          {session.outcome && <OutcomePill outcome={session.outcome} />}
          {session.github_issue && <IssueChip issue={session.github_issue} />}
          <BlockedBadge errorCount={errorCount} stuck={Boolean(session.stuck)} />
        </div>
      </div>

      <div className="mt-1 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
        <span className="truncate" data-testid="session-row-repo">
          {repoLabel}
        </span>
        {duration && (
          <>
            <span aria-hidden>·</span>
            <span>{duration}</span>
          </>
        )}
        {session.turn_count != null && (
          <>
            <span aria-hidden>·</span>
            <span>
              {session.turn_count} turn{session.turn_count === 1 ? "" : "s"}
            </span>
          </>
        )}
        {lastEventAt && (
          <>
            <span aria-hidden>·</span>
            <span title={lastEventAt.toLocaleString()}>{formatRelative(lastEventAt)}</span>
          </>
        )}
        {/* The count is worth showing at any depth; the *control* is only
            honest where a handler exists to move it. A row rendered without
            `onToggleChildren` (a depth-1 child, today) used to get a
            fully-styled button with `aria-expanded="false"` and an undefined
            `onClick`: a screen reader announced a disclosure that never
            opened and a pointer user clicked it forever. */}
        {childCount > 0 && (
          <>
            <span aria-hidden>·</span>
            {onToggleChildren ? (
              <button
                type="button"
                onClick={onToggleChildren}
                aria-expanded={expanded}
                className="relative z-10 inline-flex items-center gap-1 rounded px-1 py-0.5 hover:bg-accent hover:text-accent-foreground"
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
          </>
        )}
      </div>
    </div>
  );
}
