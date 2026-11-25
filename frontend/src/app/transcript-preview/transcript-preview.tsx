"use client";

/**
 * The conversation reader, rendered against the synthetic fixture, with no
 * network and no auth.
 *
 * WHY: this workstream has no logged-in browser, so the design cannot be
 * checked against real data. This route is the substitute — `bun run dev`,
 * open `/transcript-preview`, and every shape the reader has to survive is
 * on one page at once. It backs Playwright capture the same way
 * `/source-pill-fixture` backs `e2e/source-pill.spec.ts`.
 *
 * It mounts the REAL `ConversationView`. The earlier round of this file
 * deliberately did not — it hand-rolled a header and a static column on the
 * grounds that "a component that owns SWR hooks cannot be previewed without
 * fetching" — and that turned out to be false. Every telemetry hook the view
 * uses is a plain `useSWR(<deterministic string key>, fetcher, …)` that sets
 * only `revalidateOnFocus` / `dedupingInterval`, so an `SWRConfig` `fallback`
 * plus `revalidateOnMount: false` seeds all four keys and nothing is ever
 * requested. The cost of the hand-rolled version was that the preview could
 * not show the shipped chrome: no `SessionHeader`, no virtualiser, no height
 * chain, no plumbing toggle, no search — i.e. none of the things a reviewer
 * actually needed to look at.
 *
 * URL controls, so Playwright captures states without clicking:
 *   ?theme=dark    — renders inside the `dark` class
 *   ?plumbing=1    — clicks the view's own plumbing toggle once after mount
 *   ?expand=tools  — opens every tool card
 */

import { useEffect, useMemo, useRef } from "react";
import { useSearchParams } from "next/navigation";
import { SWRConfig } from "swr";

import { ConversationView } from "@/app/(dashboard)/transcripts/[id]/conversation/conversation-view";
import type {
  EventListResponse,
  TelemetrySessionBranchMap,
} from "@/lib/api/telemetry";

import {
  PREVIEW_FORK_ID,
  PREVIEW_SESSION_ID,
  buildPreviewSession,
  buildPreviewTree,
} from "./fixture";

// ---------------------------------------------------------------------------
// The SWR seed
// ---------------------------------------------------------------------------

const SESSION_KEY = `/api/proxy/telemetry/sessions/${PREVIEW_SESSION_ID}`;
const TREE_KEY = `${SESSION_KEY}/tree`;
const BRANCHES_KEY = `${SESSION_KEY}/branches`;
/*
 * Byte-exact, and derived the same way `useTelemetryEvents` derives it:
 * `afterSeq` is undefined and `toolClass` unset on first load, so its
 * `URLSearchParams` emits `payload_mode` then `limit` and nothing else. A key
 * that differs by one character is a cache miss, which SWR answers with a
 * real fetch to a proxy this route has no session for.
 */
const EVENTS_KEY = `${SESSION_KEY}/events?payload_mode=summary&limit=200`;

/**
 * One classification identity, shared by the events page and the branch map.
 *
 * `useSessionEvents` only lets the map re-stamp events when the two agree (or
 * the map is newer) — `branchMapAuthoritative`. Seed them with different
 * versions and the map is silently discarded, the rewind stops grouping, and
 * the preview quietly shows a shape the real reader never renders.
 */
const PREVIEW_BRANCH_VERSION = "preview-1";
const PREVIEW_BRANCH_CLASSIFIED_AT = 1780000000;

function buildFallback(): Record<string, unknown> {
  const { session, events } = buildPreviewSession();
  const abandoned = events
    .filter((event) => event.branch === "abandoned")
    .map((event) => ({ seq: event.seq, fork_id: PREVIEW_FORK_ID }));

  const branches: TelemetrySessionBranchMap = {
    branching: "computed",
    branch_version: PREVIEW_BRANCH_VERSION,
    branch_classified_at: PREVIEW_BRANCH_CLASSIFIED_AT,
    truncated: false,
    abandoned,
  };

  const page: EventListResponse = {
    events,
    // The fixture is one page. `null` is what keeps "Load more" off the
    // screen, which is also what the real reader shows for a session this
    // size.
    next_after_seq: null,
    branching: "computed",
    branch_version: PREVIEW_BRANCH_VERSION,
    branch_classified_at: PREVIEW_BRANCH_CLASSIFIED_AT,
  };

  return {
    [SESSION_KEY]: session,
    [TREE_KEY]: buildPreviewTree(),
    [BRANCHES_KEY]: branches,
    [EVENTS_KEY]: page,
  };
}

// ---------------------------------------------------------------------------
// URL controls
// ---------------------------------------------------------------------------

/**
 * Run `apply` against this preview's subtree until it reports it found
 * something to do, and keep running it as the subtree changes.
 *
 * Both controls need this for the same reason: the list is VIRTUALISED. At
 * the first effect tick the scroll container has not been measured, so zero
 * rows are mounted and a one-shot querySelectorAll matches nothing; and later,
 * scrolling mounts cards that were never on screen when the URL was read. The
 * observer covers both without polling. Every `apply` here is guarded on the
 * DOM state it is about to change, so re-running it is a no-op rather than a
 * toggle — which is what stops the observer's own mutations from looping.
 */
function useApplyToSubtree(
  root: React.RefObject<HTMLElement | null>,
  enabled: boolean,
  apply: (root: HTMLElement) => void,
) {
  // `apply` is a module-level function at both call sites, so it belongs in
  // the dep list rather than behind a ref — there is nothing to stabilise.
  useEffect(() => {
    const element = root.current;
    if (!enabled || !element) return;
    const run = () => apply(element);
    run();
    const observer = new MutationObserver(run);
    observer.observe(element, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [root, enabled, apply]);
}

/**
 * `?expand=tools`. The tool card owns its own open state — `ToolCardShell`
 * takes no `defaultOpen` — so the only way to drive it from the URL without
 * editing a component this route does not own is to click the headers.
 * Scoped to this preview's subtree and guarded on `aria-expanded`.
 */
function expandAllTools(root: HTMLElement): void {
  root
    .querySelectorAll<HTMLButtonElement>(
      '[data-testid="conversation-tool-wall"] > button[aria-expanded="false"],' +
        '[data-testid="conversation-tool-card"] > button[aria-expanded="false"],' +
        '[data-testid="conversation-subagent-card"] > button[aria-expanded="false"]',
    )
    .forEach((button) => button.click());
}

/**
 * `?plumbing=1`. Plumbing is `ConversationView`'s own state now, reachable
 * only through its toggle, so the URL control is one click on that button.
 *
 * Guarded on the button's label rather than on a class: `variant` is rendered
 * as a bag of utility classes that a restyle is free to change, while the
 * label is the button's contract with the reader — "Hide plumbing" can only
 * mean the rows are already shown.
 */
function showPlumbingOnce(root: HTMLElement): void {
  const button = root.querySelector<HTMLButtonElement>(
    '[data-testid="transcripts-show-plumbing"]',
  );
  if (!button) return;
  if ((button.textContent ?? "").trim().startsWith("Hide")) return;
  button.click();
}

/**
 * `?theme=dark`, applied to `<html>` rather than to a wrapper div.
 *
 * A nested `.dark` looks like it should work — the variant is class-driven
 * (`@custom-variant dark (&:where(.dark, .dark *))`) and custom properties
 * inherit. It does not. Tailwind v4's `@theme` hoists `--color-background:
 * var(--background)` onto `:root`, where the `var()` is substituted once
 * against the LIGHT value; every descendant then inherits that already-
 * resolved colour, so overriding `--background` further down the tree changes
 * nothing. `bg-background` reads `--color-background`, so the theme only
 * flips when `.dark` sits at or above the element `@theme` resolved on.
 *
 * Verified, not assumed: with the class on a wrapper div, `--background` read
 * `lab(2.75% 0 0)` while `--color-background` still read `lab(100% 0 0)` and
 * the page painted white.
 */
function useDocumentDarkClass(enabled: boolean) {
  useEffect(() => {
    if (!enabled) return;
    const root = document.documentElement;
    root.classList.add("dark");
    return () => root.classList.remove("dark");
  }, [enabled]);
}

export function TranscriptPreview() {
  const params = useSearchParams();
  const dark = params.get("theme") === "dark";
  const showPlumbing = params.get("plumbing") === "1";
  const expandTools = params.get("expand") === "tools";
  const root = useRef<HTMLElement>(null);

  const fallback = useMemo(() => buildFallback(), []);

  useApplyToSubtree(root, expandTools, expandAllTools);
  useApplyToSubtree(root, showPlumbing, showPlumbingOnce);
  useDocumentDarkClass(dark);

  return (
    <SWRConfig
      value={{
        fallback,
        // Belt and braces around the fallback: the seed answers the first
        // render, and these stop SWR asking the proxy for a second opinion it
        // would answer with a redirect to /login.
        revalidateOnMount: false,
        revalidateIfStale: false,
        revalidateOnReconnect: false,
        revalidateOnFocus: false,
        shouldRetryOnError: false,
        refreshInterval: 0,
        // A cache private to this subtree, so a preview never writes the
        // fixture into the cache a real session would read.
        provider: () => new Map(),
      }}
    >
      {/*
        The dashboard shell's own classes, copied verbatim from
        `(dashboard)/layout.tsx` rather than approximated. This IS the height
        chain the reader depends on — `ConversationView`'s root is `h-full
        min-h-0`, and the virtualised column under it is `flex-1 overflow-auto`
        — so a preview that wrapped it in anything else would be verifying a
        layout that does not ship.

        Note what it is NOT: height-definite below `md`. The outer div is
        `min-h-dvh` and only `md:h-dvh`, so at narrow widths `main` has no
        resolved height and `h-full` inside it falls back to auto — the column
        stops owning the scroll and the page scrolls as a whole. That is the
        shared layout's behaviour, not this route's; do not "fix" it here.

        There is no `Sidebar` because the preview is outside `(dashboard)`.
        The classes are what the chain is made of, not the sibling.
      */}
      <div className="flex min-h-dvh flex-col md:h-dvh md:flex-row md:overflow-hidden">
        <main
          ref={root}
          className="flex min-w-0 flex-1 flex-col p-4 md:overflow-y-auto md:p-6"
          data-testid="transcript-preview"
          // The three URL controls, mirrored into the DOM. `?expand=tools` and
          // `?plumbing=1` are applied by clicking after mount, so without this
          // there is nothing in the markup distinguishing "requested" from
          // "happened to do nothing" — and a capture cannot assert it.
          data-theme={dark ? "dark" : "light"}
          data-plumbing={showPlumbing ? "on" : "off"}
          data-expand={expandTools ? "tools" : "none"}
        >
          <ConversationView sessionId={PREVIEW_SESSION_ID} />
        </main>
      </div>
    </SWRConfig>
  );
}
