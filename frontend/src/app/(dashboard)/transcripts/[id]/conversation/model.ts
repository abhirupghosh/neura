/**
 * The conversation model: an ordered event log folded into turns.
 *
 * Pure and side-effect free — no React, no network, no `Date.now()`. That is
 * the point: `buildConversation` is memoised on the event array alone, so a
 * "show plumbing" toggle re-filters an already-built model instead of
 * re-parsing every payload. `showPlumbing` is therefore NOT a builder input;
 * markers always land in `blocks` carrying a `plumbing` flag and
 * `flattenConversation` decides what a reader sees.
 *
 * Input contract: events ordered by `seq` ascending, which is what the
 * backend returns (see the header comment on `../page.tsx`).
 *
 * This module is the contract the view components code against. Changing a
 * name or a shape here is a cross-lane change.
 */

import type {
  TelemetryEvent,
  TelemetrySpeaker,
  TelemetryTool,
  TelemetryToolClass,
} from "@/lib/api/telemetry";

import { NARRATIVE_TYPES, PLUMBING_TYPES } from "../../_components/event-stream";
import { classifyEventToolClassKey } from "../tool-class";
import {
  extractBlocks,
  extractDurationMs,
  extractExitCode,
  extractHookOutcome,
  extractSubagentSpawn,
  isCompactionEvent,
  readString,
} from "./payload";

// ---------------------------------------------------------------------------
// Shapes
// ---------------------------------------------------------------------------

export type ConversationMarkerVariant =
  | "compaction"
  | "hook_blocked"
  | "hook"
  | "interruption"
  | "permission"
  | "plan"
  | "denial"
  | "system"
  | "other";

/** A tool call's outcome, folded onto the call it belongs to. */
export interface ConversationToolResult {
  seq: number;
  eventId: string;
  text: string | null;
  isError: boolean;
  exitCode: number | null;
  durationMs: number | null;
  event: TelemetryEvent;
}

export type ConversationBlock =
  | { kind: "text"; id: string; seq: number; text: string }
  | {
      kind: "thinking";
      id: string;
      seq: number;
      text: string | null;
      redacted: boolean;
      /** Null unless the event carried one — most providers do not. */
      durationMs: number | null;
    }
  | {
      kind: "tool";
      id: string;
      seq: number;
      toolUseId: string | null;
      name: string;
      toolClass: TelemetryToolClass;
      inputSummary: string | null;
      input: unknown;
      callEvent: TelemetryEvent;
      /** Null while the call is unresolved — no result event arrived. */
      result: ConversationToolResult | null;
    }
  | {
      kind: "subagent";
      id: string;
      seq: number;
      subagentType: string | null;
      description: string | null;
      event: TelemetryEvent;
    }
  | {
      kind: "marker";
      id: string;
      seq: number;
      variant: ConversationMarkerVariant;
      label: string;
      detail: string | null;
      event: TelemetryEvent;
      /**
       * True for structure a reader does not need in order to follow the
       * conversation. Filtered by `flattenConversation`, never by the builder.
       */
      plumbing: boolean;
    }
  | {
      kind: "rewind";
      id: string;
      seq: number;
      forkId: string;
      events: TelemetryEvent[];
      startSeq: number;
      endSeq: number;
    };

export type ConversationTextBlock = Extract<ConversationBlock, { kind: "text" }>;
export type ConversationThinkingBlock = Extract<ConversationBlock, { kind: "thinking" }>;
export type ConversationToolBlock = Extract<ConversationBlock, { kind: "tool" }>;
export type ConversationSubagentBlock = Extract<ConversationBlock, { kind: "subagent" }>;
export type ConversationMarkerBlock = Extract<ConversationBlock, { kind: "marker" }>;
export type ConversationRewindBlock = Extract<ConversationBlock, { kind: "rewind" }>;

export interface ConversationPrompt {
  event: TelemetryEvent;
  seq: number;
  text: string;
  speaker: TelemetrySpeaker | null;
  /** The harness wrote this, not a person. */
  injected: boolean;
  occurredAt: string;
}

export interface ConversationTurn {
  id: string;
  startSeq: number;
  endSeq: number;
  /** Null on the leading turn — whatever happened before the first prompt. */
  prompt: ConversationPrompt | null;
  blocks: ConversationBlock[];
  startedAt: string | null;
  endedAt: string | null;
  /** Every event that formed this turn was subagent work. */
  sidechain: boolean;
}

export interface ConversationModel {
  turns: ConversationTurn[];
  /** EVERY consumed seq → its turn index. Deep links must land somewhere. */
  turnIndexBySeq: Map<number, number>;
  counts: {
    turns: number;
    tools: number;
    plumbing: number;
    rewound: number;
    toolErrors: number;
  };
}

// ---------------------------------------------------------------------------
// Builder
// ---------------------------------------------------------------------------

/** Event types whose display body is a person (or harness) talking. */
const PROMPT_EVENT_TYPES = new Set(["user_message", "user"]);

/**
 * Types that are pure structure and carry no block of their own. A member of
 * this set that produced nothing else becomes a `system` marker.
 */
const SYSTEM_MARKER_TYPES = new Set([
  "system_message",
  "session_meta",
  "turn_context",
  "token_usage",
  "event_msg",
  "response_item",
]);

/** Abandoned events with no fork id still need a grouping key. */
const UNLABELLED_FORK = "unknown";

const MARKER_LABELS: Record<ConversationMarkerVariant, string> = {
  compaction: "Context compacted",
  hook_blocked: "Hook blocked this step",
  hook: "Hook ran",
  interruption: "Interrupted",
  permission: "Permission mode changed",
  plan: "Plan updated",
  denial: "Tool call denied",
  system: "System",
  other: "Event",
};

interface WorkingTurn {
  id: string;
  startSeq: number;
  endSeq: number;
  prompt: ConversationPrompt | null;
  blocks: ConversationBlock[];
  startedAt: string | null;
  endedAt: string | null;
  eventCount: number;
  sidechainCount: number;
  /** Tool blocks in this turn still waiting for a result, oldest first. */
  unresolved: ConversationToolBlock[];
}

function isSidechainEvent(event: TelemetryEvent): boolean {
  const value = (event.payload as Record<string, unknown> | undefined)?.isSidechain;
  return value === true || (typeof value === "string" && value.trim().toLowerCase() === "true");
}

function markerDetail(event: TelemetryEvent): string | null {
  const payload = (event.payload ?? {}) as Record<string, unknown>;
  return readString(payload, "text", "message", "reason", "status", "mode", "type");
}

/**
 * Plumbing-by-default for a type nobody named explicitly. Narrative wins over
 * plumbing, the same precedence `isPlumbingEvent` uses in the Events view.
 */
function defaultPlumbing(event: TelemetryEvent): boolean {
  if (NARRATIVE_TYPES.has(event.type)) return false;
  return PLUMBING_TYPES.has(event.type);
}

export function buildConversation(
  events: TelemetryEvent[],
  options: { tool: TelemetryTool | "unknown"; groupRewinds: boolean },
): ConversationModel {
  const turns: ConversationTurn[] = [];
  const working: WorkingTurn[] = [];
  const turnIndexBySeq = new Map<number, number>();
  const counts = { turns: 0, tools: 0, plumbing: 0, rewound: 0, toolErrors: 0 };
  /** Tool blocks keyed by the id their result will quote back. */
  const pendingByToolUseId = new Map<string, ConversationToolBlock>();
  /*
   * How many markers each event has already pushed. One event can push
   * several — a type-branch marker, then one per unmatched tool_result, then
   * the `truncated` cap — and `flattenConversation` turns a block id into a
   * `rowId` that is BOTH the React key and the virtualizer's measurement key.
   * Two rows under one key is a duplicate-key warning and one cached height
   * for two differently-sized rows.
   */
  const markerCountByEvent = new Map<string, number>();

  const openTurn = (event: TelemetryEvent, prompt: ConversationPrompt | null): WorkingTurn => {
    const turn: WorkingTurn = {
      // Content identity, not position: a re-fetch that shifts indices keeps
      // the same React keys and the same deep links.
      id: `turn-${event.id}`,
      startSeq: event.seq,
      endSeq: event.seq,
      prompt,
      blocks: [],
      startedAt: event.occurred_at ?? null,
      endedAt: event.occurred_at ?? null,
      eventCount: 0,
      sidechainCount: 0,
      unresolved: [],
    };
    working.push(turn);
    return turn;
  };

  const currentTurn = (event: TelemetryEvent): WorkingTurn =>
    working.length > 0 ? working[working.length - 1] : openTurn(event, null);

  /** Attribute an event to a turn: seq map, span, timestamps, sidechain. */
  const attribute = (turn: WorkingTurn, event: TelemetryEvent) => {
    turnIndexBySeq.set(event.seq, working.length - 1);
    if (event.seq < turn.startSeq) turn.startSeq = event.seq;
    if (event.seq > turn.endSeq) turn.endSeq = event.seq;
    if (event.occurred_at) {
      if (!turn.startedAt) turn.startedAt = event.occurred_at;
      turn.endedAt = event.occurred_at;
    }
    turn.eventCount += 1;
    if (isSidechainEvent(event)) turn.sidechainCount += 1;
  };

  const pushMarker = (
    turn: WorkingTurn,
    event: TelemetryEvent,
    variant: ConversationMarkerVariant,
    plumbing: boolean,
    detail: string | null,
    label?: string,
  ) => {
    const ordinal = markerCountByEvent.get(event.id) ?? 0;
    markerCountByEvent.set(event.id, ordinal + 1);
    turn.blocks.push({
      kind: "marker",
      id: `blk-${event.id}-m${ordinal}`,
      seq: event.seq,
      variant,
      label: label ?? MARKER_LABELS[variant],
      detail,
      event,
      plumbing,
    });
    if (plumbing) counts.plumbing += 1;
  };

  for (let i = 0; i < events.length; i += 1) {
    const event = events[i];

    // --- Rewound subtrees ------------------------------------------------
    // A maximal consecutive run of `branch === "abandoned"` sharing one
    // fork id collapses to ONE block, mirroring `compressEventStream`. A
    // prompt inside an abandoned run does NOT open a turn: the user rewound
    // away from it, so it is not part of the conversation's spine.
    if (options.groupRewinds && event.branch === "abandoned") {
      const forkId = event.fork_id ?? UNLABELLED_FORK;
      const run: TelemetryEvent[] = [];
      let j = i;
      while (
        j < events.length &&
        events[j].branch === "abandoned" &&
        (events[j].fork_id ?? UNLABELLED_FORK) === forkId
      ) {
        run.push(events[j]);
        j += 1;
      }
      i = j - 1;

      const turn = currentTurn(run[0]);
      const first = run[0];
      const last = run[run.length - 1];
      turn.blocks.push({
        kind: "rewind",
        id: `fork-${forkId}-${first.id}-${last.id}`,
        seq: first.seq,
        forkId,
        events: run,
        startSeq: first.seq,
        endSeq: last.seq,
      });
      for (const abandoned of run) attribute(turn, abandoned);
      counts.rewound += run.length;
      continue;
    }

    const blocks = extractBlocks(event, options.tool);
    const hasProse = blocks.some((b) => b.kind === "text" || b.kind === "thinking");
    const hasToolResult = blocks.some((b) => b.kind === "tool_result");
    const compaction = isCompactionEvent(event);

    // --- Turn boundary ---------------------------------------------------
    // A `user_message` whose blocks are ONLY tool_results is Claude's
    // tool-output carrier, not a prompt — the backend already says so by
    // classifying its speaker as `tool_result`. A compaction summary turn
    // arrives as a user_message too, and is a marker rather than a prompt.
    if (PROMPT_EVENT_TYPES.has(event.type) && hasProse && !hasToolResult && !compaction) {
      const text = blocks
        .filter((b): b is Extract<typeof b, { kind: "text" }> => b.kind === "text")
        .map((b) => b.text)
        .join("\n\n");
      const speaker = event.speaker ?? null;
      const turn = openTurn(event, {
        event,
        seq: event.seq,
        text,
        speaker,
        // `speaker` is on the wire (derived by `classify_speaker`); never
        // guess from the text. `unknown` is the normal human case for
        // Codex/Grok, which emit no userType at all.
        injected: speaker !== null && speaker !== "human" && speaker !== "unknown",
        occurredAt: event.occurred_at,
      });
      attribute(turn, event);
      // Thinking that arrived on the prompt event still belongs to the turn.
      for (const [index, block] of blocks.entries()) {
        if (block.kind !== "thinking") continue;
        turn.blocks.push({
          kind: "thinking",
          id: `blk-${event.id}-${index}`,
          seq: event.seq,
          text: block.text,
          redacted: block.redacted,
          durationMs: extractDurationMs(event),
        });
      }
      continue;
    }

    const turn = currentTurn(event);
    attribute(turn, event);

    // --- Markers ---------------------------------------------------------
    // Ordered most-specific first. `compaction`, `interruption`, `plan`,
    // `denial` and a BLOCKING hook are not plumbing: each changed what
    // happened, so the reader sees them without opting in.
    let markerEmitted = false;
    if (compaction) {
      pushMarker(turn, event, "compaction", false, markerDetail(event));
      markerEmitted = true;
    } else if (event.type === "hook_event") {
      const hook = extractHookOutcome(event);
      const blocking = hook?.blocking === true;
      pushMarker(
        turn,
        event,
        blocking ? "hook_blocked" : "hook",
        !blocking,
        hook?.text ?? markerDetail(event),
      );
      markerEmitted = true;
    } else if (event.type === "interruption") {
      pushMarker(turn, event, "interruption", false, markerDetail(event));
      markerEmitted = true;
    } else if (event.type === "permission_mode_change") {
      pushMarker(turn, event, "permission", true, markerDetail(event));
      markerEmitted = true;
    } else if (event.type === "plan_update") {
      pushMarker(turn, event, "plan", false, markerDetail(event));
      markerEmitted = true;
    } else if (event.type === "tool_denial") {
      pushMarker(turn, event, "denial", false, markerDetail(event));
      markerEmitted = true;
    }

    // --- Subagent spawns -------------------------------------------------
    // Only a real `subagent_spawn` event becomes a `subagent` block. A
    // `Task` tool_use stays a tool block so it can still pair with its
    // result; `toolClass: "subagent"` is what labels it as a spawn.
    if (event.type === "subagent_spawn") {
      const spawn = extractSubagentSpawn(event);
      turn.blocks.push({
        kind: "subagent",
        id: `blk-${event.id}-subagent`,
        seq: event.seq,
        subagentType: spawn?.subagentType ?? null,
        description: spawn?.description ?? null,
        event,
      });
      continue;
    }

    // --- Blocks ----------------------------------------------------------
    let produced = markerEmitted;
    for (const [index, block] of blocks.entries()) {
      const id = `blk-${event.id}-${index}`;
      if (block.kind === "text") {
        turn.blocks.push({ kind: "text", id, seq: event.seq, text: block.text });
        produced = true;
      } else if (block.kind === "thinking") {
        // Deliberate departure from the Events view: `reasoning` is in
        // PLUMBING_TYPES there, but here a Codex reasoning item is the
        // assistant thinking out loud — conversation, not plumbing.
        turn.blocks.push({
          kind: "thinking",
          id,
          seq: event.seq,
          text: block.text,
          redacted: block.redacted,
          durationMs: extractDurationMs(event),
        });
        produced = true;
      } else if (block.kind === "tool_use") {
        const toolBlock: ConversationToolBlock = {
          kind: "tool",
          id,
          seq: event.seq,
          toolUseId: block.toolUseId,
          name: block.name ?? "tool",
          toolClass: classifyEventToolClassKey(event.type, block.name),
          inputSummary: block.inputSummary,
          input: block.input,
          callEvent: event,
          result: null,
        };
        turn.blocks.push(toolBlock);
        turn.unresolved.push(toolBlock);
        if (block.toolUseId) pendingByToolUseId.set(block.toolUseId, toolBlock);
        counts.tools += 1;
        produced = true;
      } else if (block.kind === "tool_result") {
        const target = resolveToolResult(turn, pendingByToolUseId, block.toolUseId, event.seq);
        if (target) {
          target.result = {
            seq: event.seq,
            eventId: event.id,
            text: block.text,
            isError: block.isError,
            exitCode: extractExitCode(event),
            durationMs: extractDurationMs(event),
            event,
          };
          if (block.isError) counts.toolErrors += 1;
        } else {
          /*
           * Never silently dropped, and never plumbing: an unmatched result
           * is tool OUTPUT the reader came for. It is also the normal case
           * mid-session — `jumpTo` refetches a window anchored ~50 events
           * before the target, so every call issued before that boundary is
           * simply not loaded and each of its results arrives orphaned.
           * Classified as plumbing it would vanish at the default toggle,
           * leaving a passage whose tool outputs are missing with nothing
           * saying so.
           */
          pushMarker(turn, event, "other", false, block.text, "Tool result (unmatched)");
        }
        produced = true;
      } else if (block.kind === "truncated") {
        pushMarker(
          turn,
          event,
          "other",
          true,
          null,
          `${block.dropped} more block${block.dropped === 1 ? "" : "s"} not shown`,
        );
        produced = true;
      }
    }

    if (!produced) {
      const variant: ConversationMarkerVariant = SYSTEM_MARKER_TYPES.has(event.type)
        ? "system"
        : "other";
      pushMarker(
        turn,
        event,
        variant,
        variant === "system" ? true : defaultPlumbing(event),
        markerDetail(event),
        variant === "other" ? event.type : undefined,
      );
    }
  }

  for (const turn of working) {
    turns.push({
      id: turn.id,
      startSeq: turn.startSeq,
      endSeq: turn.endSeq,
      prompt: turn.prompt,
      blocks: turn.blocks,
      startedAt: turn.startedAt,
      endedAt: turn.endedAt,
      sidechain: turn.eventCount > 0 && turn.sidechainCount === turn.eventCount,
    });
  }
  counts.turns = turns.length;

  return { turns, turnIndexBySeq, counts };
}

/**
 * Which call does this result belong to?
 *
 * An id that matches a pending call wins. A result with NO id falls back to
 * call order inside the same turn — FIFO over that turn's still-unresolved
 * calls, which is what a legacy summary payload (no ids on either side) needs.
 * A result that DOES carry an id and matches nothing is an orphan, not a
 * guess: pairing it with an unrelated call would invent a fact.
 */
function resolveToolResult(
  turn: WorkingTurn,
  pendingByToolUseId: Map<string, ConversationToolBlock>,
  toolUseId: string | null,
  seq: number,
): ConversationToolBlock | null {
  if (toolUseId) {
    const pending = pendingByToolUseId.get(toolUseId);
    if (!pending) return null;
    pendingByToolUseId.delete(toolUseId);
    dropUnresolved(turn, pending);
    return pending;
  }
  const index = turn.unresolved.findIndex((block) => block.seq < seq);
  if (index === -1) return null;
  const [block] = turn.unresolved.splice(index, 1);
  if (block.toolUseId) pendingByToolUseId.delete(block.toolUseId);
  return block;
}

function dropUnresolved(turn: WorkingTurn, block: ConversationToolBlock) {
  const index = turn.unresolved.indexOf(block);
  if (index !== -1) turn.unresolved.splice(index, 1);
}

// ---------------------------------------------------------------------------
// Flattening
// ---------------------------------------------------------------------------

export type ConversationRow =
  | { kind: "prompt"; rowId: string; turnIndex: number; turn: ConversationTurn }
  | {
      kind: "block";
      rowId: string;
      turnIndex: number;
      turn: ConversationTurn;
      block: ConversationBlock;
      isFirstBlock: boolean;
      isLastBlock: boolean;
    };

/**
 * The model as the reader sees it: one entry per ROW, plus the seq → row
 * lookup every "go to this event" path needs.
 *
 * Every seq the builder consumed resolves to a row that is actually on
 * screen: a hidden plumbing marker resolves to its turn's first row, and a
 * seq inside a rewind run resolves to the rewind block's row. A reader cannot
 * be scrolled to a row that is not there.
 */
export function flattenConversation(
  model: ConversationModel,
  options: { showPlumbing: boolean },
): { rows: ConversationRow[]; rowIndexBySeq: Map<number, number> } {
  const rows: ConversationRow[] = [];
  const rowIndexBySeq = new Map<number, number>();
  const firstRowByTurn = new Map<number, number>();

  const note = (seq: number, index: number) => {
    if (!rowIndexBySeq.has(seq)) rowIndexBySeq.set(seq, index);
  };

  model.turns.forEach((turn, turnIndex) => {
    if (turn.prompt) {
      const index = rows.length;
      firstRowByTurn.set(turnIndex, index);
      rows.push({ kind: "prompt", rowId: `row-${turn.id}`, turnIndex, turn });
      note(turn.prompt.seq, index);
    }

    const visible = turn.blocks.filter(
      (block) => options.showPlumbing || block.kind !== "marker" || !block.plumbing,
    );
    visible.forEach((block, position) => {
      const index = rows.length;
      if (!firstRowByTurn.has(turnIndex)) firstRowByTurn.set(turnIndex, index);
      rows.push({
        kind: "block",
        rowId: `row-${block.id}`,
        turnIndex,
        turn,
        block,
        isFirstBlock: position === 0,
        isLastBlock: position === visible.length - 1,
      });
      note(block.seq, index);
      if (block.kind === "tool" && block.result) note(block.result.seq, index);
      if (block.kind === "rewind") {
        for (const event of block.events) note(event.seq, index);
      }
    });
  });

  // Anything not on a row of its own — a hidden plumbing marker, an event
  // that produced nothing — lands on its turn's first row.
  for (const [seq, turnIndex] of model.turnIndexBySeq) {
    if (rowIndexBySeq.has(seq)) continue;
    const fallback = firstRowByTurn.get(turnIndex);
    if (fallback !== undefined) rowIndexBySeq.set(seq, fallback);
  }

  return { rows, rowIndexBySeq };
}
