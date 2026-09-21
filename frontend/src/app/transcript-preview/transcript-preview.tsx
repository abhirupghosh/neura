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
 * Deliberately does NOT import a `ConversationView`: that component owns the
 * SWR hooks, and a preview that fetches is not a preview. It calls the real
 * `buildConversation` / `flattenConversation` and renders the real row
 * components, so what you see here is what the live reader does — the only
 * thing swapped out is where the events came from.
 *
 * URL controls, so Playwright captures states without clicking:
 *   ?theme=dark    — renders inside the `dark` class
 *   ?plumbing=1    — shows the plumbing rows the reader hides by default
 *   ?expand=tools  — opens every tool card
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";

import { cn } from "@/lib/utils";
import {
  TextBlockView,
  ThinkingBlockView,
} from "@/app/(dashboard)/transcripts/[id]/conversation/block-views";
import {
  InlineMarker,
  RewindGroup,
} from "@/app/(dashboard)/transcripts/[id]/conversation/markers";
import { PromptCard } from "@/app/(dashboard)/transcripts/[id]/conversation/prompt-card";
import {
  SubagentCard,
  ToolCard,
} from "@/app/(dashboard)/transcripts/[id]/conversation/tool-card";
import {
  buildConversation,
  flattenConversation,
  type ConversationBlock,
  type ConversationRow,
} from "@/app/(dashboard)/transcripts/[id]/conversation/model";

import { buildPreviewSession } from "./fixture";

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------

/**
 * The single reading column, shared by the sticky header and the rows so the
 * two line up on the same left edge.
 *
 * 44rem less the 1.5rem gutters is ~656px, which is where `max-w-[72ch]` puts
 * assistant prose at `text-sm`. Matching them deliberately: a tool card wider
 * than the paragraph above it reads as a different kind of object.
 */
const COLUMN = "mx-auto w-full max-w-[44rem] px-6";

/** True when this row and the one above it are both tool-ish cards. */
function isToolRun(rows: ConversationRow[], index: number): boolean {
  const isCard = (row: ConversationRow | undefined) =>
    row?.kind === "block" && (row.block.kind === "tool" || row.block.kind === "subagent");
  return isCard(rows[index]) && isCard(rows[index - 1]);
}

function BlockView({ block }: { block: ConversationBlock }) {
  switch (block.kind) {
    case "text":
      return <TextBlockView block={block} />;
    case "thinking":
      return <ThinkingBlockView block={block} />;
    case "tool":
      return <ToolCard block={block} />;
    case "subagent":
      return <SubagentCard block={block} />;
    case "rewind":
      return <RewindBlock block={block} />;
    case "marker":
      return <InlineMarker block={block} />;
  }
}

/**
 * A rewound run. The builder hands back the abandoned EVENTS rather than
 * folded blocks, so the preview shows the run's shape (type and seq per
 * event) instead of pretending it rendered work that was undone.
 */
function RewindBlock({ block }: { block: Extract<ConversationBlock, { kind: "rewind" }> }) {
  const [expanded, setExpanded] = useState(false);
  return (
    <RewindGroup block={block} expanded={expanded} onToggle={() => setExpanded((v) => !v)}>
      <ul className="space-y-0.5">
        {block.events.map((event) => (
          <li key={event.id} className="font-mono text-[10px] text-muted-foreground">
            #{event.seq} {event.type}
          </li>
        ))}
      </ul>
    </RewindGroup>
  );
}

/**
 * `?expand=tools`. The tool card owns its own open state — `ToolCardShell`
 * takes no `defaultOpen` — so the only way to drive it from the URL without
 * editing a component this route does not own is to click the headers once
 * after mount. Scoped to this preview's subtree and guarded on
 * `aria-expanded`, so it is idempotent.
 */
function useExpandAllTools(root: React.RefObject<HTMLDivElement | null>, enabled: boolean) {
  useEffect(() => {
    if (!enabled || !root.current) return;
    root.current
      .querySelectorAll<HTMLButtonElement>(
        '[data-testid="conversation-tool-card"] > button[aria-expanded="false"],' +
          '[data-testid="conversation-subagent-card"] > button[aria-expanded="false"]',
      )
      .forEach((button) => button.click());
  }, [root, enabled]);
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
  const root = useRef<HTMLDivElement>(null);

  const { session, events } = useMemo(() => buildPreviewSession(), []);
  const model = useMemo(
    () => buildConversation(events, { tool: session.tool, groupRewinds: true }),
    [events, session.tool],
  );
  const { rows } = useMemo(
    () => flattenConversation(model, { showPlumbing }),
    [model, showPlumbing],
  );

  useExpandAllTools(root, expandTools);
  useDocumentDarkClass(dark);

  return (
    <div className={cn(dark && "dark")}>
      <main
        ref={root}
        className="min-h-screen bg-background pb-24 text-foreground"
        data-testid="transcript-preview"
        // The three URL controls, mirrored into the DOM. `?expand=tools` is
        // applied by clicking headers after mount, so without this there is
        // nothing in the markup distinguishing "expand requested" from
        // "expand happened to open nothing" — and a capture cannot assert it.
        data-theme={dark ? "dark" : "light"}
        data-plumbing={showPlumbing ? "on" : "off"}
        data-expand={expandTools ? "tools" : "none"}
      >
        {/*
          Sticky, because the only thing telling a reader whose work this is
          sits at the very top of a page that is thousands of pixels long.
          Opaque rather than blurred: there is no depth to suggest here, and a
          translucent bar over scrolling monospace shimmers.
        */}
        <header
          className="sticky top-0 z-10 border-b bg-background"
          data-testid="preview-session-header"
        >
          <div className={cn(COLUMN, "flex items-baseline gap-3 py-2.5")}>
            <h1 className="shrink-0 text-sm font-semibold">{session.nick}</h1>
            {/*
              One row, not a wrapping one. Round 2 let this wrap, and the
              counts landed right-aligned on a second line under the title —
              an orphan that read as a separate element. The repo line is the
              part that can afford to lose characters, so it is the only thing
              that truncates.
            */}
            <p className="min-w-0 flex-1 truncate font-mono text-[11px] text-muted-foreground">
              {session.repo_full_name} · {session.branch} · {session.tool}
            </p>
            {/*
              Counts, not prose. The round-1 sentence ("Synthetic fixture. No
              network…") restated the route's own name and pushed the first
              prompt toward the fold, which is the one thing this header must
              not do.
            */}
            <p className="shrink-0 font-mono text-[11px] text-muted-foreground">
              {model.counts.turns} turns · {model.counts.tools} tools ·{" "}
              {model.counts.toolErrors} failed · {model.counts.rewound} rewound
              {showPlumbing ? ` · ${model.counts.plumbing} plumbing` : ""}
            </p>
          </div>
        </header>

        {/*
          ONE column, at the prose measure.
          Round 1 ran the rows at full container width while `TextBlockView`
          and `PromptCard` clamp themselves to `max-w-[72ch]`. The result was
          two measures on one page: paragraphs ending a third of the way
          across, and every tool card and prompt tint stretching the whole
          1216px behind them — a wall of chrome around a narrow ribbon of
          text. Constraining the container instead makes prose, prompts and
          tool cards share an edge, which is what makes the page read as a
          conversation rather than a log with quotes in it.
        */}
        <div className={cn(COLUMN, "pt-4")}>
          {rows.map((row, index) =>
            row.kind === "prompt" ? (
              // A prompt opens a turn: give the section the turn's testid so
              // Playwright can address turns, not rows. The generous top
              // padding is the turn boundary — a rule here would compete with
              // the markers, which are already hairlines.
              <section
                key={row.rowId}
                className="pt-10 first:pt-0"
                data-testid={`preview-turn-${row.turnIndex}`}
              >
                <PromptCard turn={row.turn} />
              </section>
            ) : (
              <div
                key={row.rowId}
                // A run of back-to-back tool calls is one action, so it gets
                // one gap. Round 2 spaced every row equally and three
                // consecutive cards read as three separate events stacked in
                // a wall; tightening the run lets the eye take it as a single
                // quiet block and skip it.
                className={cn(isToolRun(rows, index) ? "mt-1" : "mt-3")}
                data-testid={`preview-row-${index}`}
                data-row-kind={row.block.kind}
              >
                <BlockView block={row.block} />
              </div>
            ),
          )}
        </div>
      </main>
    </div>
  );
}
