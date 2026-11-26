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
 * metadata about here — and they only earn their row when there are any. One
 * chip per child was fine for the three-child sessions it was designed
 * against and a ~470px wall on the real 110-child parent, which is why the
 * list now collapses behind a disclosure and the whole bar is height-capped.
 *
 * Tokens and cost are deliberately absent: the summary payload drops
 * `message.usage` (`api_telemetry.py` reads only `content` and `role`), so
 * there is nothing to show that would not be invented.
 */

import { useId, useState } from "react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { ArrowLeft, Boxes, ChevronRight, CornerLeftUp, GitBranch, Users } from "lucide-react";

import { ToolMark, toolMarkLabel } from "@/components/tool-mark";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatRelative } from "@/lib/format-relative";
import { cn } from "@/lib/utils";
import type {
  TelemetrySession,
  TelemetrySessionRepoRef,
  TelemetrySessionTree,
} from "@/lib/api/telemetry";

import { isSentinelDate } from "../../_components/event-stream";
import {
  CHILDREN_OPEN_PARAM,
  childSessionsHref,
  sessionHref,
  toolBadgeClass,
} from "../../_components/session-chrome";
import { ORPHAN_LABEL, ORPHAN_TITLE } from "../../_components/session-row";
// Same module cycle `conversation-view.tsx` already relies on: both bindings
// are hoisted declarations read at render time, never at module evaluation.
import { isSessionLive } from "../page";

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

/** How many "also touched" names the bar spells out before it counts the rest. */
const MAX_ALSO_TOUCHED = 2;

function repoRefLabel(ref: TelemetrySessionRepoRef): string {
  return ref.repo_owner ? `${ref.repo_owner}/${ref.repo_name}` : ref.repo_name;
}

/**
 * `also touched neura-frontend, UI +1` — the other repositories a session
 * worked in (path prefixes, and jev's secondary repositories). Names only, no
 * owner: the bar is one line and the owner is in the tooltip.
 */
export function formatAlsoTouched(refs: readonly TelemetrySessionRepoRef[]): string | null {
  if (refs.length === 0) return null;
  const shown = refs.slice(0, MAX_ALSO_TOUCHED).map((ref) => ref.repo_name);
  const rest = refs.length - shown.length;
  return `also touched ${shown.join(", ")}${rest > 0 ? ` +${rest}` : ""}`;
}

function alsoTouchedTitle(refs: readonly TelemetrySessionRepoRef[]): string {
  return refs
    .map((ref) => {
      const how =
        ref.source === "jev"
          ? `inferred from the transcript${
              ref.confidence != null ? `, p=${ref.confidence.toFixed(2)}` : ""
            }`
          : "files under it";
      return `${repoRefLabel(ref)} (${how})`;
    })
    .join("\n");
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

function Separator({ className }: { className?: string }) {
  return (
    <span aria-hidden className={cn("text-muted-foreground/40", className)}>
      ·
    </span>
  );
}

/**
 * How many children the disclosure lists before it stops counting.
 *
 * The panel scrolls, so this is not a layout constraint — it is a reading
 * one. Nobody picks a destination out of 110 anchors, and rendering them all
 * is exactly the wall this component just stopped building. Eight is roughly
 * the panel's height at `max-h-40`; past that a reader wants the graph view,
 * which is one click away in the same bar.
 */
const MAX_LISTED_CHILDREN = 8;

/**
 * At or below this many children the names go straight in the bar.
 *
 * A disclosure that hides one name behind a click labelled "1 subagent run"
 * trades a known destination for an unknown one and saves no space — a single
 * chip row is ~18px. So the fold only earns itself once there is a list worth
 * folding. Bounded by construction (`slice`), so no session can widen it.
 */
const INLINE_CHILD_MAX = 2;

function childLabel(node: TelemetrySessionTree["children"][number]): string {
  return node.session.nick || node.rel || node.session.tool;
}

/** What to call the session an agent run hangs under, in one short label. */
function parentLabel(node: TelemetrySessionTree["ancestors"][number]): string {
  const { session } = node;
  const named = session.nick || session.digest_title || session.first_prompt_preview;
  return named?.trim() || "parent session";
}

/**
 * The child-session list: inline for one or two, folded past that.
 *
 * Both forms sit IN the identity line rather than under it. A second flow row
 * is what the 110 chips were, and the bar's whole claim is to be one line.
 * Not in the control group either, tempting as that is: the group is
 * `shrink-0`, so anything put there comes straight out of the identity
 * column's width — parked beside the view toggle this left the repo name 101px
 * at 390px wide and cost more wrapped rows than it saved.
 *
 * The open panel is ABSOLUTELY POSITIONED against the header. Two reasons,
 * and either alone would decide it: the header clips its own flow content to
 * `max-h-[88px]` (see `SessionHeader`), so a panel in the flow would be
 * erased; and opening a list of places to go should not shove the
 * conversation down the screen. Its containing block is the header itself —
 * the nearest positioned ancestor, `sticky` — which is the clip's PARENT, so
 * the clip does not reach it.
 */
/** `done · 45s` / `running` — what the tree row itself can say about a child. */
function childState(node: TelemetrySessionTree["children"][number]): {
  status: "running" | "done";
  duration: string | null;
} {
  const { started_at: startedAt, last_event_at: lastEventAt } = node.session;
  const duration = formatDuration(startedAt, lastEventAt);
  // ELAPSED TIME IS NOT EVIDENCE OF COMPLETION. Every session that produced
  // an event has some, so `lastEventAt > startedAt` labelled a subagent still
  // actively working "done" — and a legitimately instant one "running". The
  // honest question is the one the live poll already asks: has anything
  // arrived recently?
  return { status: isSessionLive(node.session) ? "running" : "done", duration };
}

function ChildSessions({
  nodes,
  graphHref,
  defaultOpen = false,
}: {
  nodes: TelemetrySessionTree["children"];
  /** Where `+N more` goes — the one surface that can show a list this long. */
  graphHref: string;
  /**
   * Start with the list open: the reader followed a list row's "N subagent
   * runs" link here (`?children=open`), and this page is the only place the
   * list shows them.
   */
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const panelId = useId();

  if (nodes.length === 0) return null;

  if (nodes.length <= INLINE_CHILD_MAX) {
    return (
      <nav
        className="flex min-w-0 items-center gap-1 text-[11px]"
        aria-label="Child sessions"
        data-testid="conversation-header-children"
      >
        {nodes.slice(0, INLINE_CHILD_MAX).map((node) => (
          <Link
            key={node.session.id}
            href={sessionHref(node.session)}
            // Two 12rem chips do not fit the ~374px line a 390px viewport
            // leaves, so at that width they were what pushed the bar past its
            // cap. Narrower below `sm`, full width once there is room.
            className="max-w-[7rem] truncate rounded border px-1.5 py-0.5 text-muted-foreground hover:text-foreground sm:max-w-[12rem]"
          >
            {childLabel(node)}
          </Link>
        ))}
      </nav>
    );
  }

  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        aria-label={`${nodes.length} subagent runs`}
        data-testid="conversation-header-subagents"
        onClick={() => setOpen((previous) => !previous)}
        className="inline-flex shrink-0 items-center gap-1 rounded text-[11px] text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <ChevronRight
          aria-hidden
          className={cn("size-3 transition-transform", open && "rotate-90")}
        />
        {/*
          Icon-and-count below `sm`, for the same reason the Graph link drops
          its word there: spelled out, this control is ~120px of a ~374px bar
          and it takes the space out of the repo name beside it. `aria-label`
          keeps the full phrase for a screen reader at every width.
        */}
        <Users aria-hidden className="size-3" />
        {nodes.length}
        <span className="hidden sm:inline">subagent runs</span>
      </button>
      {open ? (
        <nav
          id={panelId}
          aria-label="Child sessions"
          data-testid="conversation-header-children"
          /*
            `shadow-lg ring-1` rather than `shadow-md`: the panel opens over
            the conversation, and against a translucent header a hairline
            shadow left the prose underneath showing through the list of
            places to go.
          */
          className="absolute left-1 top-full z-20 mt-1 max-h-40 w-64 overflow-auto rounded-md border bg-background p-1 text-[11px] shadow-lg ring-1 ring-border"
        >
          {nodes.slice(0, MAX_LISTED_CHILDREN).map((node) => {
            const state = childState(node);
            return (
              <Link
                key={node.session.id}
                href={sessionHref(node.session)}
                className="flex items-center gap-1.5 truncate rounded px-1.5 py-1 text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                {/*
                  A name alone does not say which of 110 runs is worth
                  opening. The dot and the length do — and they are already
                  on the tree row this link is built from.
                */}
                <span
                  aria-hidden
                  data-status={state.status}
                  className={cn(
                    "size-1.5 shrink-0 rounded-full",
                    state.status === "running" ? "bg-primary" : "bg-muted-foreground/50",
                  )}
                />
                <span className="min-w-0 flex-1 truncate">{childLabel(node)}</span>
                <span className="shrink-0 font-mono text-[10px] text-muted-foreground/70">
                  {state.duration ?? state.status}
                </span>
              </Link>
            );
          })}
          {/*
            The tail was a dead `<p>`: a reader who scrolled the panel to the
            bottom looking for the other 102 runs found a sentence. The graph
            is where a list that long is actually navigable.
          */}
          {nodes.length > MAX_LISTED_CHILDREN ? (
            <Link
              href={`${graphHref}`}
              className="block rounded px-1.5 py-1 text-muted-foreground/70 underline-offset-2 hover:bg-muted hover:text-foreground hover:underline"
            >
              +{nodes.length - MAX_LISTED_CHILDREN} more — see them all in the graph
            </Link>
          ) : null}
        </nav>
      ) : null}
    </>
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
  // Transcripts are team-readable, so a reader can be in someone else's
  // session. `/sessions/{id}` resolves the owner's name; `/tree` does not.
  const ownerName = session?.owner_name ?? current?.owner_name ?? null;
  // Filled by `/sessions/{id}` only (not `/tree`), like the owner's name.
  const alsoTouched = session?.also_touched ?? current?.also_touched ?? [];
  const alsoTouchedLabel = formatAlsoTouched(alsoTouched);
  const repoInferred = (session?.repo_source ?? current?.repo_source) === "jev";
  const childrenOpen = useSearchParams()?.get(CHILDREN_OPEN_PARAM) === "open";
  // An agent run is reached only from its parent's page, so its own page has
  // to lead back there: the immediate parent, the last of the ancestors.
  const ancestors = tree?.ancestors ?? [];
  const parentNode = ancestors.length > 0 ? ancestors[ancestors.length - 1] : null;
  const orphanReason = session?.orphan_reason ?? current?.orphan_reason ?? null;

  return (
    <header
      /*
        OPAQUE below `md`, translucent above it. On a 390px column the blur
        reads as a bug rather than as depth: the bar is two rows tall and
        the prompt text scrolling under it stayed legible THROUGH the repo
        name and the subagent disclosure. A phone has no room for a
        see-through header, and nothing is gained by pretending it does.
      */
      className="sticky top-0 z-10 border-b bg-background md:bg-background/80 md:backdrop-blur md:supports-[backdrop-filter]:bg-background/60"
      data-testid="conversation-session-header"
    >
      <div className="flex items-start gap-2 px-1 py-1.5 sm:py-2">
        {/*
          THE CLIP COVERS IDENTITY ONLY — never a control.

          The cap keeps the bar one line-ish instead of the ~470px wall it
          replaced, and it lives here rather than on the <header> so the
          child-session disclosure panel (absolutely positioned against the
          header, which is the clip's PARENT) can hang below it instead of
          being erased by it.

          What it must NOT contain is the view toggle and the Graph link. They
          were last in flow order inside the clip, so they were the first
          thing `overflow-hidden` ate: two child sessions with long nicks push
          the wrapper to ~109px at 390px wide and the whole control group ends
          up below the cap, unreachable — `overflow-hidden` means there is
          nothing to scroll to, and clicks at that height land on the
          conversation underneath. Identity degrades gracefully when it is
          clipped; controls do not degrade, they disappear.

          88px is the whole budget for the HEADER, bottom rule included, so
          the cap is that minus what the header adds AROUND it — which is why
          it tracks the padding: `py-1.5` (12px) plus the 1px rule below `sm`,
          `py-2` (16px) plus the rule above it. Capping the clip at the full
          88 ignored that and let the header measure 92px, which is the budget
          accounting the e2e assertion caught. Measured header: 45px at 1280,
          57px at 768, 88px at 390. `min-h-7` matches the control group's
          height so a single-line bar still reads as one row.
        */}
        <div
          className="max-h-[75px] min-w-0 flex-1 overflow-hidden sm:max-h-[71px]"
          data-testid="conversation-header-identity"
        >
          <div className="flex min-h-7 min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
            {/*
              Below `sm` the arrow carries the link alone: the word costs ~70px
              of a 358px line, and a back arrow is the one label a phone reader
              does not need spelled out. `aria-label` keeps it named anyway.
            */}
            <Link
              href="/transcripts"
              aria-label="Transcripts"
              className="inline-flex items-center gap-1 hover:text-foreground"
            >
              <ArrowLeft aria-hidden className="size-3" />
              <span className="hidden sm:inline">Transcripts</span>
            </Link>
            {parentNode ? (
              // The transcripts list never shows an agent run, so the way back
              // from one is its parent, not the list.
              <Link
                href={childSessionsHref(parentNode.session)}
                className="inline-flex min-w-0 max-w-[10rem] items-center gap-1 hover:text-foreground"
                title={`Started by ${parentLabel(parentNode)}`}
                data-testid="conversation-header-parent"
              >
                <CornerLeftUp aria-hidden className="size-3 shrink-0" />
                <span className="truncate">{parentLabel(parentNode)}</span>
              </Link>
            ) : orphanReason ? (
              <span
                className="shrink-0 text-[10px] text-muted-foreground/80"
                title={ORPHAN_TITLE[orphanReason]}
                data-testid="conversation-header-orphan"
              >
                {ORPHAN_LABEL[orphanReason]}
              </span>
            ) : null}
            {repoLabel ? (
              <>
                {/*
                  Dropped below `sm` along with the back link's word: the dot
                  plus its two gaps is 20px of a ~101px identity column, and
                  with it there the repo cannot shrink onto the arrow's line
                  and takes a wrapped row of its own.
                */}
                <Separator className="hidden sm:inline" />
                <span
                  className="min-w-0 truncate font-medium text-foreground"
                  data-testid="conversation-header-repo"
                  title={
                    repoInferred
                      ? `${repoLabel} — inferred from the transcript (no path or git evidence)`
                      : repoLabel
                  }
                >
                  {repoLabel}
                </span>
                {/*
                  A model's reading, not an observation: say so, quietly. Hidden
                  below `sm` with the other secondary identity details.
                */}
                {repoInferred ? (
                  <span
                    className="hidden text-[10px] text-muted-foreground/70 sm:inline"
                    data-testid="conversation-header-repo-inferred"
                  >
                    inferred
                  </span>
                ) : null}
              </>
            ) : null}
            {alsoTouchedLabel ? (
              <span
                className="hidden min-w-0 truncate sm:inline"
                data-testid="conversation-header-also-touched"
                title={alsoTouchedTitle(alsoTouched)}
              >
                {alsoTouchedLabel}
              </span>
            ) : null}
            {current?.branch ? (
              <span
                className="inline-flex min-w-0 items-center gap-1"
                data-testid="conversation-header-branch"
              >
                <GitBranch aria-hidden className="size-3 shrink-0" />
                <span className="truncate">{current.branch}</span>
              </span>
            ) : null}
            {current?.tool ? (
              <Badge
                variant="outline"
                aria-label={toolMarkLabel(current.tool)}
                className={cn("h-5 px-1", toolBadgeClass(current.tool))}
                data-testid="conversation-header-tool"
              >
                <ToolMark tool={current.tool} />
              </Badge>
            ) : null}
            {/* Hidden below `sm` with started / duration: same budget. */}
            {ownerName ? (
              <>
                <Separator className="hidden sm:inline" />
                <span className="hidden sm:inline" data-testid="conversation-header-owner">
                  {ownerName}
                </span>
              </>
            ) : null}
            {/*
              Below `sm` the bar is ~390px wide and every item in it is
              competing: repo, branch, tool, the view toggle and Graph. `started`
              and `duration` are the two a reader can get elsewhere (the Events
              view shows both), so they are what goes — hidden rather than
              truncated, because half a duration is worse than none.
            */}
            {started ? (
              <>
                <Separator className="hidden sm:inline" />
                <span className="hidden sm:inline" data-testid="conversation-header-started">
                  {started}
                </span>
              </>
            ) : null}
            {duration ? (
              <>
                <Separator className="hidden sm:inline" />
                <span className="hidden sm:inline" data-testid="conversation-header-duration">
                  {duration}
                </span>
              </>
            ) : null}
            <ChildSessions
              nodes={children}
              graphHref={`${baseHref}/graph`}
              defaultOpen={childrenOpen}
            />
          </div>
        </div>

        <div
          className="flex shrink-0 items-center gap-1"
          data-testid="conversation-header-controls"
        >
          <ViewToggle
            baseHref={baseHref}
            seq={seq}
            view={view}
            onViewChange={onViewChange}
          />
          {/*
            `nativeButton={false}`: the child is an anchor, and Base UI
            otherwise logs "a component that acts as a button expected a
            native <button>" on every load of this route.
          */}
          <Button
            asChild
            nativeButton={false}
            variant="ghost"
            size="sm"
            className="h-11 gap-1.5 px-2 text-xs sm:h-7"
          >
            <Link
              href={`${baseHref}/graph`}
              aria-label="Graph"
              data-testid="open-session-graph"
            >
              <Boxes aria-hidden className="size-3.5" />
              <span>Graph</span>
            </Link>
          </Button>
        </div>
      </div>
      <div className="flex flex-wrap gap-x-2 px-1 pb-1 text-xs text-muted-foreground sm:hidden">
        {started ? <span>{started}</span> : null}
        {duration ? <span>{duration}</span> : null}
        {children.length > 0 ? (
          <span>
            {children.length} subagent run{children.length === 1 ? "" : "s"}
          </span>
        ) : null}
      </div>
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
