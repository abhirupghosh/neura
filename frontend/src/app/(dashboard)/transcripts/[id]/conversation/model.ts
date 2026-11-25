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
  /** A tool result whose call is not in the loaded window — carries real output. */
  | "orphan_result"
  /** The harness reporting on background work (`<task-notification>`), not a person. */
  | "task_notification"
  | "other";

/**
 * What a harness task notification says, read out of its envelope.
 *
 * Claude Code writes `<task-notification>` with `<task-id>`, `<status>` and
 * `<summary>` children (plus `<result>` when a subagent finished); Codex writes
 * `<subagent_notification`. A field is null when the envelope does not carry
 * it; the raw text always rides on the marker's `detail`.
 */
export interface TaskNotificationFields {
  taskId: string | null;
  status: string | null;
  summary: string | null;
  /** The summary payload clipped the text, so `detail` is not the whole body. */
  truncated: boolean;
}

/**
 * One marker behind a disclosure: what it was, what it said, and where to
 * find it. A merged `System (2)` row carries two of these, so it expands to
 * two labelled rows rather than to its members' details run together.
 */
export interface ConversationMarkerEntry {
  id: string;
  seq: number;
  /** The payload's own name — the event type, for a system marker. */
  label: string | null;
  detail: string | null;
}

/** A tool call's outcome, folded onto the call it belongs to. */
export interface ConversationToolResult {
  seq: number;
  eventId: string;
  text: string | null;
  isError: boolean;
  exitCode: number | null;
  durationMs: number | null;
  event: TelemetryEvent;
  /**
   * The result EVENT answered more than one call. The harness batches every
   * `tool_result` for a round of parallel calls into one `user_message`, so
   * its `occurred_at` is the batch's wall clock and says nothing about any
   * single call — which is exactly what makes a derived duration a lie here.
   */
  batched?: boolean;
}

export type ConversationBlock =
  | {
      kind: "text";
      id: string;
      seq: number;
      text: string;
      /**
       * The server CLIPPED this text (summary mode caps a block at 500
       * chars). The view offers the full payload off this flag — without it
       * a long answer simply ended, and a search hit past the cut pointed at
       * text that could never be displayed.
       */
      truncated: boolean;
      /** Carried so the view can fetch `payload_mode=full` for the tail. */
      event: TelemetryEvent;
      /**
       * The instant the event carried, for the hover meta line. A text block
       * showed `#4` where the tool card beside it showed `#4 · 17:30:04`,
       * for no better reason than that nobody threaded the prop.
       */
      occurredAt: string | null;
    }
  | {
      kind: "thinking";
      id: string;
      seq: number;
      text: string | null;
      redacted: boolean;
      /** Same contract as a text block's. */
      truncated: boolean;
      event: TelemetryEvent;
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
      /**
       * The edit hunk the backend precomputed (`diff_preview`), `-`/`+`
       * prefixed. Summary mode is the only mode this view requests and it
       * drops `input`, so without this an edit card had no diff to draw.
       */
      diffPreview: string | null;
      callEvent: TelemetryEvent;
      /** Null while the call is unresolved — no result event arrived. */
      result: ConversationToolResult | null;
      /**
       * The call EVENT carried more than one `tool_use` — a round of parallel
       * calls issued in one assistant message. Every sibling then shares a
       * `callEvent.occurred_at`, so the gap to a result is the round's wall
       * clock, not this call's. See `toolDurationMs` in `tool-card.tsx`.
       */
      parallelCall?: boolean;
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
      /**
       * What the payload behind this marker IS, for the expanded row's left
       * column — the event type for a system marker, null when the label
       * already says it. `System (2)` used to expand to the two bare words
       * `session_meta` / `turn_context`, which told the reader nothing they
       * did not already have from the label.
       */
      detailLabel: string | null;
      /**
       * One entry per marker this row stands for, so a merged group expands
       * to labelled rows rather than to its members' details concatenated.
       * Set by `collapseMarkerRuns`; always at least one entry there.
       */
      entries?: ConversationMarkerEntry[];
      /** Set on a `task_notification` marker only. */
      notification?: TaskNotificationFields;
      event: TelemetryEvent;
      /**
       * True for structure a reader does not need in order to follow the
       * conversation. Filtered by `flattenConversation`, never by the builder.
       */
      plumbing: boolean;
      /**
       * How many consecutive markers this one stands for. Set ONLY by
       * `flattenConversation`, on the clone it puts on the group's row — the
       * builder is memoised on events alone and knows nothing about grouping.
       * Absent (or 1) means the marker stands for itself.
       */
      mergedCount?: number;
    }
  | {
      kind: "rewind";
      id: string;
      seq: number;
      forkId: string;
      events: TelemetryEvent[];
      /**
       * The abandoned run folded exactly like kept work, for the disclosure.
       * Expanding a rewind is precisely the question "what was tried before
       * this was undone", and a list of raw event types cannot answer it.
       * Empty only when the run folded to nothing.
       */
      blocks: ConversationBlock[];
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
  // Worded per event by `pushMarker` (it carries the result's own seq); this
  // is the fallback for a hand-built block.
  orphan_result: "Result without a call",
  task_notification: "Task notification",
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

/** The opening tag of a task notification, wherever a preamble left it. */
const TASK_NOTIFICATION_OPEN = /<(?:task-notification|subagent_notification)\b[^>]*>/;

/**
 * Where the envelope's own fields end: the first free-form child. A subagent's
 * `<result>` or a Monitor's `<event>` holds whatever was written or printed,
 * `<status>` included, so nothing at or after it is read as a field.
 */
const ENVELOPE_BODY_START = /<(?:result|event)>/;
/** A status is one word (`completed`, `failed`, `killed`); anything longer is not one. */
const MAX_STATUS_CHARS = 40;

/** One CLOSED child element's text, on one line; null when absent, empty or unclosed. */
function envelopeField(head: string, name: string): string | null {
  const match = new RegExp(`<${name}>([\\s\\S]*?)</${name}>`).exec(head);
  const value = match?.[1]?.replace(/\s+/g, " ").trim();
  return value ? value : null;
}

/**
 * Read a task notification's envelope, defensively.
 *
 * A regex, not an XML parser: the body is not well-formed XML (a `<result>`
 * holds whatever a subagent wrote, and summary mode can cut it mid-tag), and
 * the row only needs the status and the one-line summary. Fields are read
 * from the envelope's HEAD only (before the first `<result>` / `<event>`) and
 * only when closed: a clipped `<summary>` reads as absent rather than as a
 * half sentence, and a Monitor event (which has no `<status>` of its own)
 * never borrows one from the output it carries. Without a Claude envelope at
 * all (a Codex `<subagent_notification`), the text with its tags stripped
 * stands in for the summary, so the row still says something.
 */
export function parseTaskNotification(text: string, truncated = false): TaskNotificationFields {
  const open = TASK_NOTIFICATION_OPEN.exec(text);
  const body = open ? text.slice(open.index) : text;
  const bodyStart = ENVELOPE_BODY_START.exec(body);
  const head = bodyStart ? body.slice(0, bodyStart.index) : body;
  const status = envelopeField(head, "status");
  const claudeEnvelope = body.startsWith("<task-notification");
  const fallback = claudeEnvelope
    ? null
    : body
        .replace(/<[^>]*>/g, " ")
        .replace(/\s+/g, " ")
        .trim()
        .slice(0, 200) || null;
  return {
    taskId: envelopeField(head, "task-id"),
    status: status && status.length <= MAX_STATUS_CHARS ? status : null,
    summary: envelopeField(head, "summary") ?? fallback,
    truncated,
  };
}

/** `12.4k`, `940` — token counts, at the precision anyone reads them at. */
function compactCount(value: unknown): string | null {
  const n = typeof value === "number" ? value : typeof value === "string" ? Number(value) : NaN;
  if (!Number.isFinite(n)) return null;
  return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(Math.trunc(n));
}

/** The last two path segments — a cwd is identified by its tail, not its root. */
function tailPath(value: string): string {
  const parts = value.split("/").filter(Boolean);
  return parts.length <= 2 ? value : `…/${parts.slice(-2).join("/")}`;
}

/**
 * What a plumbing event actually SAYS, in one line.
 *
 * `System (2)` expanding to the two words `session_meta` / `turn_context` is
 * a disclosure that costs a click and repays nothing: the reader already had
 * the type from the label. These events all carry numbers or identifiers that
 * are the whole reason anyone opens the row — which model, which directory,
 * how many tokens — so this reads them out per type, and a type it does not
 * know falls back to a bounded dump of the payload rather than to the type
 * name a second time.
 */
export function summarizePlumbing(event: TelemetryEvent): string | null {
  const payload = (event.payload ?? {}) as Record<string, unknown>;

  if (event.type === "token_usage") {
    const parts = (
      [
        ["in", compactCount(payload.input_tokens)],
        ["out", compactCount(payload.output_tokens)],
        ["cache", compactCount(payload.cache_read_input_tokens ?? payload.cache_tokens)],
      ] as [string, string | null][]
    )
      .filter((pair): pair is [string, string] => pair[1] !== null)
      .map(([label, value]) => `${label} ${value}`);
    if (parts.length > 0) return parts.join(" · ");
  }

  if (event.type === "session_meta") {
    const parts: string[] = [];
    const model = readString(payload, "model");
    if (model) parts.push(`model ${model}`);
    const cwd = readString(payload, "cwd");
    if (cwd) parts.push(`cwd ${tailPath(cwd)}`);
    const version = readString(payload, "version", "cli_version");
    if (version) parts.push(`v${version}`);
    if (payload.ended === true) parts.push("session ended");
    if (parts.length > 0) return parts.join(" · ");
  }

  if (event.type === "turn_context") {
    const parts: string[] = [];
    const turn = readString(payload, "turn_id", "turnId", "uuid");
    if (turn) parts.push(`turn ${turn}`);
    const mode = readString(payload, "permission_mode", "permissionMode");
    if (mode) parts.push(`permission ${mode}`);
    const trigger = readString(payload, "trigger", "source");
    if (trigger) parts.push(trigger);
    if (parts.length > 0) return parts.join(" · ");
  }

  const stated = markerDetail(event);
  // `markerDetail` reads `type` LAST, so on a plumbing event carrying nothing
  // else it hands back the type string — exactly the useless body this
  // function exists to replace.
  if (stated && stated !== event.type) return stated;

  try {
    const dumped = JSON.stringify(payload);
    if (!dumped || dumped.length <= 2) return null;
    return dumped.length > 200 ? `${dumped.slice(0, 199)}…` : dumped;
  } catch {
    return null;
  }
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
    /** The payload's own name, for the expanded row's left column. */
    detailLabel: string | null = null,
    notification?: TaskNotificationFields,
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
      detailLabel,
      ...(notification ? { notification } : {}),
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
        blocks: foldRewoundRun(run, options.tool),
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
    /*
     * A compaction's prose IS the marker's payload — the boundary line and
     * the summary that replaced the transcript. Pushed as ordinary text it
     * rendered OUTSIDE the divider announcing it (and, with the summary
     * arriving as its own compaction event, between two dividers).
     *
     * Deliberately NOT falling back to `markerDetail` here: on a Claude
     * `compact_boundary` that reads back the literal string
     * "compact_boundary", so a compaction with no summary would grow a
     * disclosure that opens onto its own subtype. No text, no detail, and
     * `InlineMarker` keeps the plain rule it has always drawn.
     */
    const compactionDetail = compaction
      ? blocks
          .filter((b): b is Extract<typeof b, { kind: "text" }> => b.kind === "text")
          .map((b) => b.text)
          .join("\n\n")
          .trim() || null
      : null;

    // --- Turn boundary ---------------------------------------------------
    // A `user_message` whose blocks are ONLY tool_results is Claude's
    // tool-output carrier, not a prompt — the backend already says so by
    // classifying its speaker as `tool_result`. A compaction summary turn
    // arrives as a user_message too, and is a marker rather than a prompt.
    if (PROMPT_EVENT_TYPES.has(event.type) && hasProse && !hasToolResult && !compaction) {
      const textBlocks = blocks.filter(
        (b): b is Extract<typeof b, { kind: "text" }> => b.kind === "text",
      );
      const text = textBlocks.map((b) => b.text).join("\n\n");
      const speaker = event.speaker ?? null;
      /*
       * A background task reporting back (`<task-notification>`). The harness
       * writes it as a user line with the same `userType` a person gets, which
       * is how it rendered as a prompt the reader "typed" and was counted as a
       * turn they took. It is neither: it belongs to the turn whose work it
       * reports on, as a marker the reader sees by default. Decided by the
       * backend's `speaker`, never guessed from the text here.
       */
      if (speaker === "task_notification") {
        const turn = currentTurn(event);
        attribute(turn, event);
        const truncated = textBlocks.some((b) => b.truncated === true);
        pushMarker(
          turn,
          event,
          "task_notification",
          false,
          text.trim() || null,
          undefined,
          null,
          parseTaskNotification(text, truncated),
        );
        continue;
      }
      const turn = openTurn(event, {
        event,
        seq: event.seq,
        text,
        speaker,
        // `speaker` is on the wire (derived by `classify_speaker`); never
        // guess from the text. `unknown` is the normal human case for
        // Codex/Grok, which emit no userType at all.
        //
        // ONLY `injected` and `system` are the harness talking to itself. A
        // `teammate` message is another engineer's or agent's actual typed
        // message and `parent_agent` is an orchestrator's delegation —
        // folding all four together captioned a real message "injected by
        // the harness", clamped it to three lines, and left it out of the
        // header's turn count. The Events view has kept them apart from the
        // start (`SPEAKER_LABEL` in page.tsx).
        injected: speaker === "injected" || speaker === "system",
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
          truncated: block.truncated === true,
          event,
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
      pushMarker(turn, event, "compaction", false, compactionDetail);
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
    /*
     * How many calls this one event issued, and how many it answers. Both are
     * only ever used to DISQUALIFY a derived duration: a round of parallel
     * calls shares one `occurred_at` on the way out and one on the way back,
     * so the gap between them belongs to the round, not to any member of it.
     */
    let toolUseCount = 0;
    let toolResultCount = 0;
    for (const block of blocks) {
      if (block.kind === "tool_use") toolUseCount += 1;
      else if (block.kind === "tool_result") toolResultCount += 1;
    }

    let produced = markerEmitted;
    for (const [index, block] of blocks.entries()) {
      const id = `blk-${event.id}-${index}`;
      if (block.kind === "text") {
        // Already folded into the compaction marker's `detail` above; a
        // thinking or tool block on the same event still lands normally.
        if (compaction) continue;
        turn.blocks.push({
          kind: "text",
          id,
          seq: event.seq,
          text: block.text,
          truncated: block.truncated === true,
          event,
          occurredAt: event.occurred_at ?? null,
        });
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
          truncated: block.truncated === true,
          event,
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
          diffPreview: block.diffPreview,
          callEvent: event,
          result: null,
          ...(toolUseCount > 1 ? { parallelCall: true } : {}),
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
            ...(toolResultCount > 1 ? { batched: true } : {}),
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
           *
           * Its own variant, not `other`, for two reasons: the view renders it
           * as a disclosure over `detail` (the result TEXT — a bare label the
           * reader cannot open is the output still missing), and grouping
           * leaves it alone, since every orphan carries different output.
           * Deliberately NOT a `ToolCard` with an `orphan` flag: there is no
           * call to card, and the card lives in a file this change does not own.
           */
          pushMarker(
            turn,
            event,
            "orphan_result",
            false,
            block.text,
            `Result without a call · #${event.seq}`,
          );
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
      /*
       * The payload, read out — never the type string over again. A `System`
       * row whose body is the word `session_meta` is a disclosure that costs
       * a click and repays nothing; `summarizePlumbing` reads out the model,
       * the cwd, the token counts that are the reason anyone opens it, and
       * names the type in the row's LEFT column instead.
       */
      pushMarker(
        turn,
        event,
        variant,
        variant === "system" ? true : defaultPlumbing(event),
        summarizePlumbing(event),
        variant === "other" ? event.type : undefined,
        event.type,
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
  /*
   * Turns a PERSON took, which is the only number worth reporting: the
   * leading promptless turn is whatever preceded the first prompt, and an
   * injected prompt is the harness talking to itself. Counting both told a
   * reader "7 turns" where five things had been typed.
   */
  counts.turns = turns.filter((turn) => turn.prompt !== null && !turn.prompt.injected).length;

  return { turns, turnIndexBySeq, counts };
}

/**
 * The abandoned run, folded like any other stretch of conversation.
 *
 * `groupRewinds: false` on the inner pass is what bounds the recursion: the
 * rewind branch above is the ONLY caller of this function and it is gated on
 * that flag, so the inner build cannot re-enter it. One level deep, always.
 *
 * The inner model's `counts` are discarded on purpose — the outer
 * `counts.rewound` stays event-based, and folding the same events twice would
 * double-count every tool call in the session.
 */
function foldRewoundRun(
  run: TelemetryEvent[],
  tool: TelemetryTool | "unknown",
): ConversationBlock[] {
  const inner = buildConversation(run, { tool, groupRewinds: false });
  const blocks: ConversationBlock[] = [];
  for (const turn of inner.turns) {
    // A prompt the reader rewound away from is still something they typed;
    // dropped silently, the disclosure would show the work with no sign of
    // what asked for it.
    if (turn.prompt) {
      blocks.push({
        kind: "text",
        id: `blk-${turn.prompt.event.id}-rewound-prompt`,
        seq: turn.prompt.seq,
        text: turn.prompt.text,
        // A rewound prompt is reconstructed from the turn, not from one
        // block, so there is no single clipped string to offer a tail for.
        truncated: false,
        event: turn.prompt.event,
        occurredAt: turn.prompt.occurredAt ?? null,
      });
    }
    blocks.push(...turn.blocks);
  }
  return blocks;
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
      /** >1 when this row stands for a run of merged markers. */
      mergedCount?: number;
    }
  | {
      kind: "wall";
      rowId: string;
      turnIndex: number;
      turn: ConversationTurn;
      wall: ConversationToolWall;
    };

/**
 * One collapsed run of tool-wall rows.
 *
 * Prompt cards, assistant prose, compaction dividers, task notifications, and
 * other narrative markers stay outside it. Tool cards, thinking, attachment
 * markers, and plumbing markers (once "Show plumbing" has let them through)
 * fold into this row and expand in place.
 */
export interface ConversationToolWall {
  id: string;
  entries: CollapsedBlock[];
  toolCount: number;
  thinkingCount: number;
  attachmentCount: number;
  plumbingCount: number;
  /** Sum of durations the events actually carried. Null when none did. */
  durationMs: number | null;
  /** One line, e.g. "12 tool calls" or "12 tool calls · 4.2s". */
  label: string;
}

/**
 * Markers that never merge into a COUNTED group. A blocked hook changed what
 * happened and every orphan result carries different tool output — folding
 * those away would hide content, which is the opposite of what grouping is
 * for. A compaction is here because it must never be counted, and collapses
 * by its own rule instead (`isCollapsibleMarker`).
 */
const UNMERGEABLE_MARKERS = new Set<ConversationMarkerVariant>([
  "compaction",
  "hook_blocked",
  "orphan_result",
  // Each reports on a different task: `Task notification (3)` would show the
  // first one's summary for all three.
  "task_notification",
]);

function isMergeableMarker(block: ConversationBlock): block is ConversationMarkerBlock {
  return block.kind === "marker" && !UNMERGEABLE_MARKERS.has(block.variant);
}

/**
 * A compaction folds into its neighbour but is never COUNTED.
 *
 * The harness writes a boundary and the summary that replaced the transcript
 * as two events, so the reader saw two identical rules in a row with the
 * summary stranded between them. One rule, both details behind it — and the
 * label stays singular, because "Context compacted (2)" would claim the
 * window was compacted twice.
 */
function isCollapsibleMarker(block: ConversationBlock): block is ConversationMarkerBlock {
  return block.kind === "marker" && (block.variant === "compaction" || isMergeableMarker(block));
}

/** One row's worth of blocks: what to render, and the run it stands for. */
export interface CollapsedBlock {
  /** The block to render — a clone carrying the merged detail when the run is >1. */
  block: ConversationBlock;
  /** Every block this row stands for, in order. A single entry when nothing merged. */
  members: ConversationBlock[];
  /** >1 when the row stands for a COUNTED run of merged markers. */
  mergedCount?: number;
}

/**
 * The plumbing filter and the marker merge, as one pass.
 *
 * Extracted from `flattenConversation` because the rewind disclosure needs
 * exactly the same treatment: `foldRewoundRun` runs the full builder over the
 * abandoned run, so its blocks carry plumbing markers like any other stretch
 * of conversation. Rendered raw they reintroduced both defects this pass
 * exists to prevent — the "Show plumbing" toggle silently not applying inside
 * the disclosure, and a run of identical `System` lines saying nothing four
 * times over.
 */
export function collapseMarkerRuns(
  blocks: ConversationBlock[],
  options: { showPlumbing: boolean },
): CollapsedBlock[] {
  const visible = blocks.filter(
    (block) => options.showPlumbing || block.kind !== "marker" || !block.plumbing,
  );
  const collapsed: CollapsedBlock[] = [];

  for (let position = 0; position < visible.length; position += 1) {
    const block = visible[position];
    /*
     * A run of consecutive markers sharing a variant AND a plumbing flag
     * becomes ONE entry. The entry keeps the FIRST member's id — `rowId` is
     * both the React key and the virtualizer's measurement key, so it has to
     * be stable across a re-flatten.
     */
    const members: ConversationBlock[] = [block];
    if (isCollapsibleMarker(block)) {
      while (position + members.length < visible.length) {
        const next = visible[position + members.length];
        if (
          !isCollapsibleMarker(next) ||
          next.variant !== block.variant ||
          next.plumbing !== block.plumbing
        ) {
          break;
        }
        members.push(next);
      }
    }

    // A compaction run collapses without a count — see `isCollapsibleMarker`.
    const counted = isMergeableMarker(block);
    let rowBlock = block;
    if (block.kind === "marker") {
      /*
       * Every member as its own labelled entry, ALWAYS — including a run of
       * one. Concatenating the details (which is what this did) is how
       * `System (2)` came to expand into an unattributed wall: two payloads
       * separated by a blank line, with nothing saying which was which or
       * which event either came from.
       */
      const entries: ConversationMarkerEntry[] = members.map((member) => {
        const marker = member as ConversationMarkerBlock;
        return {
          id: marker.id,
          seq: marker.seq,
          label: marker.detailLabel,
          detail: marker.detail,
        };
      });
      const detail =
        entries
          .map((entry) => entry.detail)
          .filter((text): text is string => Boolean(text))
          .join("\n\n") || null;
      rowBlock = {
        ...block,
        detail,
        entries,
        ...(counted && members.length > 1 ? { mergedCount: members.length } : {}),
      };
    }

    collapsed.push({
      block: rowBlock,
      members,
      ...(members.length > 1 && counted ? { mergedCount: members.length } : {}),
    });
    position += members.length - 1;
  }

  return collapsed;
}

/**
 * Rows that belong in the tool wall rather than on the spine of the turn.
 *
 * Compaction and task notifications are markers but they are the spine: a
 * divider the reader has to see where it happened, and a notice that work
 * finished. Plumbing markers are included only because `collapseMarkerRuns`
 * has already dropped them when plumbing is hidden, so "Show plumbing" is
 * what lets them into the wall at all.
 */
function isToolWallBlock(block: ConversationBlock): boolean {
  if (block.kind === "tool" || block.kind === "thinking") return true;
  if (block.kind !== "marker") return false;
  if (block.event.type === "attachment") return true;
  return block.plumbing;
}

function addDuration(total: number | null, ms: number | null): number | null {
  if (ms === null) return total;
  return (total ?? 0) + ms;
}

/** Same precision as a tool card's duration badge, so the two lines agree. */
function formatWallDuration(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  const minutes = Math.floor(ms / 60_000);
  const seconds = Math.round((ms % 60_000) / 1000);
  return seconds > 0 ? `${minutes}m ${seconds}s` : `${minutes}m`;
}

export function toolWallLabel(counts: {
  toolCount: number;
  thinkingCount: number;
  attachmentCount: number;
  plumbingCount: number;
  durationMs: number | null;
}): string {
  const parts: string[] = [];
  if (counts.toolCount > 0) {
    parts.push(`${counts.toolCount} tool call${counts.toolCount === 1 ? "" : "s"}`);
  }
  if (counts.thinkingCount > 0) {
    parts.push(`${counts.thinkingCount} ${counts.thinkingCount === 1 ? "thought" : "thoughts"}`);
  }
  if (counts.attachmentCount > 0) {
    parts.push(
      `${counts.attachmentCount} attachment${counts.attachmentCount === 1 ? "" : "s"}`,
    );
  }
  if (counts.plumbingCount > 0) {
    parts.push(`${counts.plumbingCount} ${counts.plumbingCount === 1 ? "event" : "events"}`);
  }
  const label = parts.join(", ") || "Details";
  if (counts.durationMs === null) return label;
  return `${label} · ${formatWallDuration(counts.durationMs)}`;
}

export function summarizeToolWall(entries: CollapsedBlock[]): ConversationToolWall {
  let toolCount = 0;
  let thinkingCount = 0;
  let attachmentCount = 0;
  let plumbingCount = 0;
  let durationMs: number | null = null;

  for (const entry of entries) {
    for (const member of entry.members) {
      if (member.kind === "tool") {
        toolCount += 1;
        durationMs = addDuration(durationMs, member.result?.durationMs ?? null);
      } else if (member.kind === "thinking") {
        thinkingCount += 1;
        durationMs = addDuration(durationMs, member.durationMs);
      } else if (member.kind === "marker") {
        if (member.event.type === "attachment") attachmentCount += 1;
        else if (member.plumbing) plumbingCount += 1;
        durationMs = addDuration(durationMs, extractDurationMs(member.event));
      }
    }
  }

  const first = entries[0]?.members[0];
  const counts = { toolCount, thinkingCount, attachmentCount, plumbingCount, durationMs };
  return {
    id: `wall-${first?.id ?? "empty"}`,
    entries,
    ...counts,
    label: toolWallLabel(counts),
  };
}

export type FoldedTurnItem =
  | { kind: "block"; entry: CollapsedBlock }
  | { kind: "wall"; wall: ConversationToolWall };

/**
 * Fold consecutive tool-wall rows into one collapsed row.
 *
 * A run of one still folds: the wall is the default shape of that work, and
 * expanding it is what puts the cards back. Anything that is not wall
 * material ends the run and stays its own row.
 */
export function foldToolWall(entries: CollapsedBlock[]): FoldedTurnItem[] {
  const folded: FoldedTurnItem[] = [];
  let run: CollapsedBlock[] = [];

  const flush = () => {
    if (run.length === 0) return;
    folded.push({ kind: "wall", wall: summarizeToolWall(run) });
    run = [];
  };

  for (const entry of entries) {
    if (isToolWallBlock(entry.block)) {
      run.push(entry);
      continue;
    }
    flush();
    folded.push({ kind: "block", entry });
  }
  flush();
  return folded;
}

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

    // The plumbing filter and the marker merge both live in
    // `collapseMarkerRuns`, so the rewind disclosure applies them identically.
    // The tool wall is a second pass over that result: it only groups rows
    // the reader would already have seen.
    const collapsed = foldToolWall(collapseMarkerRuns(turn.blocks, options));
    collapsed.forEach((item, position) => {
      const index = rows.length;
      if (!firstRowByTurn.has(turnIndex)) firstRowByTurn.set(turnIndex, index);

      if (item.kind === "wall") {
        rows.push({
          kind: "wall",
          rowId: `row-${item.wall.id}`,
          turnIndex,
          turn,
          wall: item.wall,
        });
        for (const entry of item.wall.entries) {
          for (const member of entry.members) {
            note(member.seq, index);
            if (member.kind === "tool" && member.result) note(member.result.seq, index);
          }
        }
        return;
      }

      const entry = item.entry;
      const block = entry.members[0];
      rows.push({
        kind: "block",
        rowId: `row-${block.id}`,
        turnIndex,
        turn,
        block: entry.block,
        isFirstBlock: position === 0,
        isLastBlock: position === collapsed.length - 1,
        ...(entry.mergedCount ? { mergedCount: entry.mergedCount } : {}),
      });
      // Every swallowed member still resolves here, so a deep link to a seq
      // inside the group lands on the group's row rather than nowhere.
      for (const member of entry.members) note(member.seq, index);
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
