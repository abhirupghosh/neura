import type { TelemetryEvent } from "@/lib/api/telemetry";

/**
 * Transcript-view compression. Events stay in the fetched list so the
 * inspector can still mine full payloads. This module only decides what
 * the stream should show as a card vs a collapsed group.
 */

const PLUMBING_TYPES = new Set([
  "session_meta",
  "turn_context",
  "token_usage",
  "hook_event",
  "permission_mode_change",
  "event_msg",
  "response_item",
  "reasoning",
  "world_state",
  "raw_event",
  "event",
  "system_message",
  "system",
]);

const NARRATIVE_TYPES = new Set([
  "user_message",
  "assistant_message",
  "tool_call",
  "tool_result",
  "subagent_spawn",
  "subagent",
  "plan_update",
  "plan",
  "agent_question",
  "tool_denial",
  "mcp_call",
  "exec_command_begin",
  "exec_command_end",
  "patch_apply",
  "interruption",
  "attachment",
]);

const GROUPABLE_NARRATIVE = new Set(["tool_result"]);

export type StreamItem =
  | { kind: "event"; event: TelemetryEvent }
  | {
      kind: "group";
      id: string;
      events: TelemetryEvent[];
      counts: Record<string, number>;
    }
  | {
      kind: "fork";
      id: string;
      forkId: string;
      events: TelemetryEvent[];
      counts: Record<string, number>;
    };

/** Abandoned events with no fork id still need a grouping key. */
const UNLABELLED_FORK = "unknown";

export function eventDisplayType(event: TelemetryEvent): string {
  const payload = event.payload ?? {};
  if (
    event.type === "raw_event" ||
    event.type === "event_msg" ||
    event.type === "response_item"
  ) {
    const inner = firstString(payload, "type", "subtype", "event", "name");
    if (inner && inner !== event.type) return inner;
  }
  return event.type;
}

export function isPlumbingEvent(event: TelemetryEvent): boolean {
  const display = eventDisplayType(event);
  if (NARRATIVE_TYPES.has(display) || NARRATIVE_TYPES.has(event.type)) {
    return false;
  }
  return PLUMBING_TYPES.has(display) || PLUMBING_TYPES.has(event.type);
}

/**
 * Rewound subtrees are their own stream item. A maximal consecutive run of
 * `branch === "abandoned"` events sharing one `fork_id` collapses into a
 * single `fork` item at the position where it occurs; active events keep
 * flowing through the plumbing/narrative grouping below untouched. A DAG that
 * interleaves two rewinds therefore yields one item per run, all carrying the
 * same fork id. `groupForks: false` disables the split entirely so a session
 * with no branch data (or a degraded walk) renders exactly as it did before.
 */
export function compressEventStream(
  events: TelemetryEvent[],
  options: { showPlumbing?: boolean; groupForks?: boolean } = {},
): StreamItem[] {
  const showPlumbing = options.showPlumbing === true;
  const groupForks = options.groupForks !== false;
  const items: StreamItem[] = [];
  let pending: TelemetryEvent[] = [];
  let pendingSame: TelemetryEvent[] = [];
  let pendingFork: TelemetryEvent[] = [];
  let pendingForkId: string | null = null;

  const flushFork = () => {
    if (pendingFork.length === 0) return;
    const forkEvents = pendingFork;
    items.push({
      kind: "fork",
      id: `fork-${pendingForkId}-${forkEvents[0].id}-${forkEvents[forkEvents.length - 1].id}`,
      forkId: pendingForkId ?? UNLABELLED_FORK,
      events: forkEvents,
      counts: countDisplayTypes(forkEvents),
    });
    pendingFork = [];
    pendingForkId = null;
  };

  const pushGroup = (groupEvents: TelemetryEvent[]) => {
    if (groupEvents.length === 0) return;
    items.push({
      kind: "group",
      id: `group-${groupEvents[0].id}-${groupEvents[groupEvents.length - 1].id}`,
      events: groupEvents,
      counts: countDisplayTypes(groupEvents),
    });
  };

  const flushPending = () => {
    pushGroup(pending);
    pending = [];
  };

  const flushSame = () => {
    if (pendingSame.length === 0) return;
    if (pendingSame.length === 1) {
      items.push({ kind: "event", event: pendingSame[0] });
    } else {
      pushGroup(pendingSame);
    }
    pendingSame = [];
  };

  for (const event of events) {
    if (groupForks && event.branch === "abandoned") {
      const forkId = event.fork_id ?? UNLABELLED_FORK;
      if (pendingForkId !== null && pendingForkId !== forkId) {
        flushFork();
      }
      if (pendingFork.length === 0) {
        flushSame();
        flushPending();
        pendingForkId = forkId;
      }
      pendingFork.push(event);
      continue;
    }
    flushFork();
    if (isPlumbingEvent(event)) {
      flushSame();
      if (showPlumbing) {
        const last = pending[pending.length - 1];
        if (last && eventDisplayType(last) !== eventDisplayType(event)) {
          flushPending();
        }
        pending.push(event);
      } else {
        pending.push(event);
      }
      continue;
    }
    flushPending();
    if (GROUPABLE_NARRATIVE.has(eventDisplayType(event))) {
      const last = pendingSame[pendingSame.length - 1];
      if (last && eventDisplayType(last) !== eventDisplayType(event)) {
        flushSame();
      }
      pendingSame.push(event);
      continue;
    }
    flushSame();
    items.push({ kind: "event", event });
  }
  flushFork();
  flushPending();
  flushSame();
  return items;
}

export function plumbingGroupLabel(
  counts: Record<string, number>,
  options: { hidden?: boolean } = {},
): string {
  const total = Object.values(counts).reduce((sum, n) => sum + n, 0);
  const parts = Object.entries(counts)
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([type, n]) => `${n} ${humanizeType(type)}`);
  if (options.hidden) {
    return `${total} hidden · ${parts.join(" · ")}`;
  }
  return parts.join(" · ");
}

/** e.g. `Rewound branch · 36 events · #5–#40`. */
export function forkGroupLabel(
  events: TelemetryEvent[],
  counts: Record<string, number>,
): string {
  const total = Object.values(counts).reduce((sum, n) => sum + n, 0);
  const first = events[0];
  const last = events[events.length - 1];
  const range = first && last ? ` · #${first.seq}–#${last.seq}` : "";
  return `Rewound branch · ${total} event${total === 1 ? "" : "s"}${range}`;
}

export function looksLikeSystemPrompt(text: string | null | undefined): boolean {
  if (!text) return false;
  const trimmed = text.trim();
  if (!trimmed) return false;
  if (trimmed.startsWith("<") && trimmed.includes("_mode>")) return true;
  return /^(you are\b|you'?re\b|<\|)/i.test(trimmed);
}

export function isSentinelDate(value: Date | string | null | undefined): boolean {
  if (!value) return true;
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return true;
  return date.getUTCFullYear() <= 1970;
}

export function humanizeType(type: string): string {
  return type.replace(/_/g, " ");
}

function countDisplayTypes(events: TelemetryEvent[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const event of events) {
    const key = eventDisplayType(event);
    counts[key] = (counts[key] ?? 0) + 1;
  }
  return counts;
}

function firstString(
  record: Record<string, unknown>,
  ...keys: string[]
): string | null {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return null;
}
