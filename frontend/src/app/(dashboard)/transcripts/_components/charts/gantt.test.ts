/**
 * Gantt tree-building tests (NEURA-652).
 *
 * Verifies the pure tree-walk logic in `__buildGanttRows`:
 *   1. Top-level events all sit at depth 0.
 *   2. A child of `subagent_spawn` is +1 depth.
 *   3. Non-subagent parents are pass-through (same depth).
 *   4. Pathological deep chains are clamped at `MAX_DEPTH`.
 *   5. Errors (tool_denial, is_error payload) get `isError=true`.
 */

import { describe, expect, it } from "vitest";

import { __buildGanttRows, type GanttEventInput } from "./gantt";

function evt(
  id: string,
  type: string,
  occurred_at: string,
  payload: Record<string, unknown> = {},
): GanttEventInput {
  return { id, seq: Number(id.slice(1)), type, occurred_at, payload };
}

describe("__buildGanttRows", () => {
  it("returns empty on empty input", () => {
    const out = __buildGanttRows([]);
    expect(out.rows).toEqual([]);
    expect(out.errorCount).toBe(0);
  });

  it("places top-level events at depth 0", () => {
    const out = __buildGanttRows([
      evt("e1", "user_message", "2026-05-31T10:00:00Z"),
      evt("e2", "assistant_message", "2026-05-31T10:00:05Z"),
    ]);
    expect(out.rows).toHaveLength(2);
    expect(out.rows.every((r) => r.depth === 0)).toBe(true);
  });

  it("increments depth under a subagent_spawn parent", () => {
    const out = __buildGanttRows([
      evt("e1", "subagent_spawn", "2026-05-31T10:00:00Z"),
      evt("e2", "tool_call", "2026-05-31T10:00:05Z", { parentUuid: "e1" }),
    ]);
    const childRow = out.rows.find((r) => r.id === "tool_call@1");
    expect(childRow).toBeDefined();
    expect(childRow!.depth).toBe(1);
  });

  it("passes through depth on non-subagent parents", () => {
    const out = __buildGanttRows([
      evt("e1", "assistant_message", "2026-05-31T10:00:00Z"),
      evt("e2", "tool_call", "2026-05-31T10:00:05Z", { parentUuid: "e1" }),
    ]);
    // Both at depth 0 because the parent isn't a subagent_spawn.
    const callRow = out.rows.find((r) => r.id.startsWith("tool_call"));
    expect(callRow!.depth).toBe(0);
  });

  it("clamps depth at MAX_DEPTH (4) on deep chains", () => {
    // Build a chain of 8 nested subagent spawns.
    const evts: GanttEventInput[] = [];
    for (let i = 1; i <= 8; i++) {
      evts.push(
        evt(`s${i}`, "subagent_spawn", `2026-05-31T10:00:0${i}Z`, {
          parentUuid: i === 1 ? null : `s${i - 1}`,
        }),
      );
    }
    const out = __buildGanttRows(evts);
    const deepest = out.rows.reduce((m, r) => Math.max(m, r.depth), 0);
    expect(deepest).toBeLessThanOrEqual(4);
  });

  it("flags errors on tool_denial + is_error payload", () => {
    const out = __buildGanttRows([
      evt("e1", "tool_denial", "2026-05-31T10:00:00Z"),
      evt("e2", "tool_result", "2026-05-31T10:00:05Z", { is_error: true }),
      evt("e3", "hook_event", "2026-05-31T10:00:10Z", { outcome: "blocked" }),
      evt("e4", "assistant_message", "2026-05-31T10:00:15Z"),
    ]);
    expect(out.errorCount).toBe(3);
    const denial = out.rows.find((r) => r.id.startsWith("tool_denial"));
    expect(denial!.bars[0].isError).toBe(true);
  });

  it("computes the time window across events", () => {
    const out = __buildGanttRows([
      evt("e1", "user_message", "2026-05-31T10:00:00Z"),
      evt("e2", "assistant_message", "2026-05-31T10:01:00Z"),
    ]);
    expect(out.maxMs - out.minMs).toBe(60_000);
  });
});
