"use client";

/**
 * The conversation view's chrome: one sticky line.
 *
 * The Events view's `SessionNetworkChrome` is a 130-line card — ancestors,
 * file hotspots, a memory rail, a resume command. All of that is inspection
 * furniture, and it is correct there. Here it is not: this is a reading
 * surface, and a reader scrolling a 3,000-step transcript wants the session's
 * identity pinned and nothing else competing with the text. So everything the
 * old chrome showed that is not identity stays on the Events view, one click
 * away through the segmented control.
 *
 * Child sessions are the one exception — they are places to GO from here, not
 * metadata about here — and they only earn their row when there are any.
 *
 * Tokens and cost are deliberately absent: the summary payload drops
 * `message.usage` (`api_telemetry.py` reads only `content` and `role`), so
 * there is nothing to show that would not be invented.
 */

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { ArrowLeft, Boxes, GitBranch } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatRelative } from "@/lib/format-relative";
import { cn } from "@/lib/utils";
import type { TelemetrySession, TelemetrySessionTree } from "@/lib/api/telemetry";

import { isSentinelDate } from "../../_components/event-stream";
import { sessionHref, toolBadgeClass } from "../../_components/session-chrome";

export type SessionHeaderView = "conversation" | "events";

/**
 * Same output shape as `session-chrome.tsx`'s `formatRepoOrCwd`, re-derived
 * because that one is module-private there. The `#branch` suffix is dropped:
 * the branch gets its own labelled slot in this bar.
 */
export function formatRepoOrCwd(session: TelemetrySession): string {
  if (session.repo_matched && session.repo_full_name) return session.repo_full_name;
  if (session.repo_owner && session.repo_name) {
    return `${session.repo_owner}/${session.repo_name}`;
  }
  if (session.cwd) {
    return session.cwd.length > 80 ? "…" + session.cwd.slice(session.cwd.length - 79) : session.cwd;
  }
  return "(no repo context)";
}

/** `1h 12m`, `12m`, `41s`. Null when either end is missing or a sentinel. */
export function formatDuration(
  startedAt: string | null | undefined,
  lastEventAt: string | null | undefined,
): string | null {
  if (isSentinelDate(startedAt) || isSentinelDate(lastEventAt)) return null;
  const ms = new Date(lastEventAt as string).getTime() - new Date(startedAt as string).getTime();
  if (!Number.isFinite(ms) || ms < 0) return null;
  const totalMinutes = Math.floor(ms / 60_000);
  if (totalMinutes < 1) return `${Math.max(0, Math.round(ms / 1000))}s`;
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  return hours > 0 ? `${hours}h ${minutes}m` : `${minutes}m`;
}

/**
 * The route this header is actually mounted on.
 *
 * `/transcripts/agents/[id]` re-exports the same page — it is where every
 * child-session chip below points — and its breadcrumb chrome is the reason
 * that route exists. A hard-coded `/transcripts/${id}` toggle silently moves
 * the reader off it. Mirrors `TranscriptDetailBody`'s own `graphHref` /
 * `conversationHref` derivation in `page.tsx`.
 */
function useSessionBaseHref(sessionId: string): string {
  const pathname = usePathname() ?? "";
  return pathname.includes("/agents/")
    ? `/transcripts/agents/${sessionId}`
    : `/transcripts/${sessionId}`;
}

/** `?seq=` names the event the reader came for; a tab switch must keep it. */
function useSeqParam(): string | null {
  const searchParams = useSearchParams();
  const raw = searchParams?.get("seq");
  return raw && /^\d+$/.test(raw) ? raw : null;
}

function Separator() {
  return (
    <span aria-hidden className="text-muted-foreground/40">
      ·
    </span>
  );
}

export function SessionHeader({
  session,
  sessionId,
  tree,
  view,
  onViewChange,
}: {
  session: TelemetrySession | null;
  sessionId: string;
  tree: TelemetrySessionTree | undefined;
  view: SessionHeaderView;
  /** Omit to render the control as links (`?view=`), which is the default. */
  onViewChange?: (next: SessionHeaderView) => void;
}) {
  const baseHref = useSessionBaseHref(sessionId);
  const seq = useSeqParam();
  const current = tree?.session ?? session;
  const children = tree?.children ?? [];
  const repoLabel = current ? formatRepoOrCwd(current) : null;
  const startedAt = current?.started_at;
  const started =
    startedAt && !isSentinelDate(startedAt) ? formatRelative(new Date(startedAt)) : null;
  const duration = formatDuration(startedAt, current?.last_event_at);

  return (
    <header
      className="sticky top-0 z-10 border-b bg-background/80 backdrop-blur supports-[backdrop-filter]:bg-background/60"
      data-testid="conversation-session-header"
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 px-1 py-2 text-xs text-muted-foreground">
        <Link
          href="/transcripts"
          className="inline-flex shrink-0 items-center gap-1 hover:text-foreground"
        >
          <ArrowLeft aria-hidden className="size-3" />
          Transcripts
        </Link>
        {repoLabel ? (
          <>
            <Separator />
            <span
              className="min-w-0 truncate font-medium text-foreground"
              data-testid="conversation-header-repo"
              title={repoLabel}
            >
              {repoLabel}
            </span>
          </>
        ) : null}
        {current?.branch ? (
          <span
            className="inline-flex min-w-0 shrink items-center gap-1"
            data-testid="conversation-header-branch"
          >
            <GitBranch aria-hidden className="size-3 shrink-0" />
            <span className="truncate">{current.branch}</span>
          </span>
        ) : null}
        {current?.tool ? (
          <Badge
            variant="outline"
            className={cn("h-5 px-1.5 text-[10px]", toolBadgeClass(current.tool))}
            data-testid="conversation-header-tool"
          >
            {current.tool}
          </Badge>
        ) : null}
        {started ? (
          <>
            <Separator />
            <span data-testid="conversation-header-started">{started}</span>
          </>
        ) : null}
        {duration ? (
          <>
            <Separator />
            <span data-testid="conversation-header-duration">{duration}</span>
          </>
        ) : null}

        <div className="ml-auto flex shrink-0 items-center gap-1">
          <ViewToggle
            baseHref={baseHref}
            seq={seq}
            view={view}
            onViewChange={onViewChange}
          />
          <Button asChild variant="ghost" size="sm" className="h-7 gap-1.5 px-2 text-xs">
            <Link href={`${baseHref}/graph`} data-testid="open-session-graph">
              <Boxes aria-hidden className="size-3.5" />
              Graph
            </Link>
          </Button>
        </div>
      </div>

      {children.length > 0 ? (
        <nav
          className="flex flex-wrap items-center gap-1 px-1 pb-2 text-[11px]"
          aria-label="Child sessions"
          data-testid="conversation-header-children"
        >
          {children.map((node) => (
            <Link
              key={node.session.id}
              href={sessionHref(node.session)}
              className="rounded border px-1.5 py-0.5 text-muted-foreground hover:text-foreground"
            >
              {node.session.nick || node.rel || node.session.tool}
            </Link>
          ))}
        </nav>
      ) : null}
    </header>
  );
}

/**
 * Conversation | Events. Rendered as links so the view survives a reload and
 * can be shared; `onViewChange` upgrades it to buttons for a caller that
 * keeps the choice in local state.
 */
function ViewToggle({
  baseHref,
  seq,
  view,
  onViewChange,
}: {
  baseHref: string;
  seq: string | null;
  view: SessionHeaderView;
  onViewChange?: (next: SessionHeaderView) => void;
}) {
  const seqParam = seq === null ? "" : `seq=${seq}`;
  const withParams = (...params: string[]) => {
    const query = params.filter(Boolean).join("&");
    return query ? `${baseHref}?${query}` : baseHref;
  };
  const options: { value: SessionHeaderView; label: string; href: string }[] = [
    { value: "conversation", label: "Conversation", href: withParams(seqParam) },
    { value: "events", label: "Events", href: withParams("view=events", seqParam) },
  ];

  return (
    <div
      className="inline-flex items-center rounded-md border p-0.5"
      role="group"
      aria-label="Transcript view"
      data-testid="conversation-view-toggle"
    >
      {options.map((option) => {
        const active = option.value === view;
        const className = cn(
          "rounded px-2 py-0.5 text-[11px] transition-colors",
          active ? "bg-muted font-medium text-foreground" : "hover:text-foreground",
        );
        return onViewChange ? (
          <button
            key={option.value}
            type="button"
            className={className}
            aria-pressed={active}
            onClick={() => onViewChange(option.value)}
          >
            {option.label}
          </button>
        ) : (
          <Link
            key={option.value}
            href={option.href}
            className={className}
            aria-current={active ? "page" : undefined}
          >
            {option.label}
          </Link>
        );
      })}
    </div>
  );
}
