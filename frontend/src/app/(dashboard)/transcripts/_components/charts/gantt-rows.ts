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
  const eventById = new Map<string, GanttEventInput>();
  for (const e of events) eventById.set(e.id, e);

  function depthOf(e: GanttEventInput): number {
    const cached = depthById.get(e.id);
    if (cached !== undefined) return cached;
    const parentUuid =
      (e.payload?.parentUuid as string | null | undefined) ?? null;
    const parent = parentUuid ? eventById.get(parentUuid) : undefined;
    if (!parent) {
      depthById.set(e.id, 0);
      return 0;
    }
    const parentDepth = depthOf(parent);
    const inc = parent.type === "subagent_spawn" ? 1 : 0;
    const d = Math.min(GANTT_MAX_DEPTH, parentDepth + inc);
    depthById.set(e.id, d);
    return d;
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
