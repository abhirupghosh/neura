/**
 * Pure tree-walk helpers for the transcript Gantt chart.
 *
 * Kept outside the React component module so tests can import the row builder
 * without forcing the component file to export non-component values.
 */

export interface GanttEventInput {
  id: string;
  seq: number;
  type: string;
  occurred_at: string;
  payload: Record<string, unknown>;
}

export interface GanttRow {
  id: string;
  label: string;
  depth: number;
  bars: GanttBar[];
}

export interface GanttBar {
  eventId: string;
  startMs: number;
  endMs: number;
  isError: boolean;
  title: string;
}

const ROW_TYPES = [
  "user_message",
  "assistant_message",
  "system_message",
  "tool_call",
  "tool_result",
  "subagent_spawn",
  "interruption",
  "hook_event",
  "tool_denial",
  "permission_mode_change",
  "plan_update",
  "agent_question",
] as const;

const ROW_LABEL: Record<string, string> = {
  user_message: "User message",
  assistant_message: "Assistant",
  tool_call: "Tool call",
  tool_result: "Tool result",
  subagent_spawn: "Subagent",
  interruption: "Interruption",
  hook_event: "Hook",
  tool_denial: "Tool denial",
  permission_mode_change: "Permission",
  plan_update: "Plan",
  agent_question: "Agent question",
  system_message: "System",
};

export const GANTT_MAX_DEPTH = 4;

export function getGanttRowTypeIndex(rowId: string): number {
  const rowType = rowId.split("@")[0];
  return ROW_TYPES.indexOf(rowType as (typeof ROW_TYPES)[number]);
}

export function buildGanttRows(events: GanttEventInput[]): {
  rows: GanttRow[];
  minMs: number;
  maxMs: number;
  errorCount: number;
} {
  if (events.length === 0) {
    return { rows: [], minMs: 0, maxMs: 0, errorCount: 0 };
  }

  const depthById = new Map<string, number>();

  // Two key spaces live in this index, and they are NOT interchangeable:
  //   - `payload.uuid`  — the agent transcript (JSONL) uuid, which is what
  //     `payload.parentUuid` points at. This is the real lineage key.
  //   - `e.id`          — the `telemetry_events` DB row id. Used only as a
  //     fallback for payloads that carry no lineage (Codex/Grok rows, and
  //     anything recorded before summary payloads kept uuid/parentUuid).
  // uuid registrations win: the fallback is only written into free slots, so a
  // DB row id can never shadow a real JSONL uuid.
  const nodeByKey = new Map<string, GanttEventInput>();
  for (const e of events) {
    const uuid = e.payload?.uuid;
    // First registration wins, matching the event-stream compressor.
    if (typeof uuid === "string" && uuid && !nodeByKey.has(uuid)) {
      nodeByKey.set(uuid, e);
    }
  }
  for (const e of events) {
    if (!nodeByKey.has(e.id)) nodeByKey.set(e.id, e);
  }

  function parentOf(e: GanttEventInput): GanttEventInput | undefined {
    const parentUuid = e.payload?.parentUuid;
    if (typeof parentUuid !== "string" || !parentUuid) return undefined;
    const parent = nodeByKey.get(parentUuid);
    return parent && parent !== e ? parent : undefined;
  }

  /**
   * Indentation is SUBAGENT MEMBERSHIP, not ancestry.
   *
   * Claude's main thread is one long linear `parentUuid` chain: the `tool_use`
   * that spawns a subagent is an ordinary main-thread line, and every turn
   * after it chains off it. Inheriting depth down that chain therefore does not
   * indent the subagent's work — it indents the whole remainder of the session,
   * permanently, and since depth is also the lane key (`type@depth`) it re-homes
   * main-thread rows into the subagent's lanes. So the floor is re-asserted at
   * every non-sidechain event: main-thread work is depth 0 no matter what it
   * hangs off. `isSidechain` is what the daemon writes on subagent lines and
   * what `neura.telemetry.branching` already classifies on; a transcript that
   * does not carry it (Codex/Grok, pre-A3 rows) simply renders flat.
   */
  function isSidechain(e: GanttEventInput): boolean {
    const flag = e.payload?.isSidechain;
    // JSONB projects booleans to text on some read paths, so `"true"` counts —
    // mirroring `neura.telemetry.branching._flag`.
    return flag === true || (typeof flag === "string" && flag.toLowerCase() === "true");
  }

  function depthOf(start: GanttEventInput): number {
    const memo = depthById.get(start.id);
    if (memo !== undefined) return memo;

    // The ancestor walk is ITERATIVE on purpose. A transcript lineage is a
    // chain, `buildGanttRows` asks for the last event first, and
    // `GANTT_MAX_DEPTH` clamps the returned value — never the walk. A recursive
    // version therefore puts one frame per ancestor on the JS stack and throws
    // `RangeError: Maximum call stack size exceeded` on a session the reader
    // has merely paged all the way through, inside a render-phase `useMemo`,
    // which takes down the whole route.
    const chain: GanttEventInput[] = [];
    const onPath = new Set<string>();
    // The nearest ancestor we can answer without walking further, and its
    // depth. `undefined` means we ran off the end of the loaded window (or hit
    // a cycle), which for a sidechain event bottoms out at depth 1.
    let anchor: GanttEventInput | undefined;
    let anchorDepth = 0;
    let cursor: GanttEventInput | undefined = start;
    while (cursor) {
      const cached = depthById.get(cursor.id);
      if (cached !== undefined) {
        anchor = cursor;
        anchorDepth = cached;
        break;
      }
      if (!isSidechain(cursor)) {
        anchor = cursor;
        anchorDepth = 0;
        depthById.set(cursor.id, 0);
        break;
      }
      // Cyclic (or aliased-uuid) lineage: stop rather than loop, and let the
      // unwind treat it as a chain whose parent is simply unknown.
      if (onPath.has(cursor.id)) break;
      onPath.add(cursor.id);
      chain.push(cursor);
      cursor = parentOf(cursor);
    }

    // `chain` is [start, …, deepest-unresolved], so assign from the far end
    // back down to `start`, each node reading the depth just written for its
    // parent.
    let parent = anchor;
    let parentDepth = anchorDepth;
    for (let i = chain.length - 1; i >= 0; i--) {
      const node = chain[i];
      // A sidechain event is never depth 0 — it is subagent work by
      // definition — so the floor here is 1, not the parent's depth. The
      // increment fires when we cross INTO a subagent: off the main thread, or
      // through a nested spawn.
      const inc =
        parent === undefined || parent.type === "subagent_spawn" || !isSidechain(parent)
          ? 1
          : 0;
      const d = Math.min(GANTT_MAX_DEPTH, Math.max(1, parentDepth + inc));
      depthById.set(node.id, d);
      parent = node;
      parentDepth = d;
    }
    return depthById.get(start.id) ?? 0;
  }

  let minMs = Infinity;
  let maxMs = -Infinity;
  let errorCount = 0;
  const byRowKey = new Map<string, GanttRow>();

  for (const e of events) {
    const t = new Date(e.occurred_at).getTime();
    if (Number.isFinite(t)) {
      if (t < minMs) minMs = t;
      if (t > maxMs) maxMs = t;
    }
  }
  if (!Number.isFinite(minMs) || !Number.isFinite(maxMs)) {
    return { rows: [], minMs: 0, maxMs: 0, errorCount: 0 };
  }
  if (minMs === maxMs) maxMs = minMs + 1000;

  const nextByEventId = new Map<string, GanttEventInput>();
  const lastByRowKey = new Map<string, GanttEventInput>();
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    const rowKey = `${e.type}@${depthOf(e)}`;
    const next = lastByRowKey.get(rowKey);
    if (next) nextByEventId.set(e.id, next);
    lastByRowKey.set(rowKey, e);
  }

  for (let i = 0; i < events.length; i++) {
    const e = events[i];
    const t = new Date(e.occurred_at).getTime();
    if (!Number.isFinite(t)) continue;
    const depth = depthOf(e);

    const next = nextByEventId.get(e.id);
    const nextT = next
      ? new Date(next.occurred_at).getTime()
      : Math.min(maxMs, t + 5000);
    const endMs = Math.max(t + 200, Math.min(nextT, maxMs));

    const isError =
      e.type === "tool_denial" ||
      e.type === "interruption" ||
      Boolean(e.payload?.is_error) ||
      Boolean(e.payload?.error) ||
      (e.type === "hook_event" && e.payload?.outcome === "blocked");
    if (isError) errorCount++;

    const rowKey = `${e.type}@${depth}`;
    let row = byRowKey.get(rowKey);
    if (!row) {
      row = {
        id: rowKey,
        label: ROW_LABEL[e.type] ?? e.type,
        depth,
        bars: [],
      };
      byRowKey.set(rowKey, row);
    }

    row.bars.push({
      eventId: e.id,
      startMs: t,
      endMs,
      isError,
      title: makeBarTitle(e, isError),
    });
  }

  const rows = Array.from(byRowKey.values()).sort((a, b) => {
    const ai = getGanttRowTypeIndex(a.id);
    const bi = getGanttRowTypeIndex(b.id);
    if (ai !== bi) return ai - bi;
    return a.depth - b.depth;
  });

  return { rows, minMs, maxMs, errorCount };
}

function makeBarTitle(e: GanttEventInput, isError: boolean): string {
  const toolName =
    (e.payload?.tool_name as string | undefined) ??
    (e.payload?.name as string | undefined);
  const skillName = e.payload?.skill_name as string | undefined;
  const ts = new Date(e.occurred_at).toISOString();
  const prefix = isError ? "ERROR " : "";
  if (toolName) return `${prefix}${e.type}: ${toolName} @ ${ts}`;
  if (skillName) return `${prefix}${e.type}: ${skillName} @ ${ts}`;
  return `${prefix}${e.type} @ ${ts}`;
}
