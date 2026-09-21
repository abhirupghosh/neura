/**
 * Gantt tree-building tests (NEURA-652).
 *
 * Verifies the pure tree-walk logic in `buildGanttRows`:
 *   1. Top-level events all sit at depth 0.
 *   2. Sidechain (subagent) events are +1 depth, nesting on nested spawns.
 *   3. Main-thread events RETURN to depth 0 after a spawn.
 *   4. Pathological deep chains are clamped at `MAX_DEPTH`.
 *   5. Errors (tool_denial, is_error payload) get `isError=true`.
 *
 * Lineage fixtures use the production shape: `id` is the `telemetry_events` DB
 * row id, and `payload.uuid` / `payload.parentUuid` are JSONL transcript uuids.
 * The two key spaces never overlap in production, so a parent lookup keyed on
 * `id` alone silently resolves nothing.
 *
 * Depth is SUBAGENT MEMBERSHIP (`payload.isSidechain`), not ancestry — see the
 * comment on `depthOf`. Fixtures that mean "inside a subagent" must say so;
 * a `parentUuid` pointing at a spawn is not enough, because in a real Claude
 * transcript the whole main thread points (transitively) at every spawn it has
 * ever made.
 */

import { describe, expect, it } from "vitest";

import { buildGanttRows, type GanttEventInput } from "./gantt-rows";

let seqCounter = 0;

function evt(
  id: string,
  type: string,
  occurred_at: string,
  payload: Record<string, unknown> = {},
  uuid?: string,
): GanttEventInput {
  seqCounter += 1;
  return {
    id,
    seq: seqCounter,
    type,
    occurred_at,
    payload: uuid === undefined ? payload : { ...payload, uuid },
  };
}

/** Same as `evt`, but flagged as subagent (sidechain) work. */
function sub(
  id: string,
  type: string,
  occurred_at: string,
  payload: Record<string, unknown> = {},
  uuid?: string,
): GanttEventInput {
  return evt(id, type, occurred_at, { ...payload, isSidechain: true }, uuid);
}

describe("buildGanttRows", () => {
  it("returns empty on empty input", () => {
    const out = buildGanttRows([]);
    expect(out.rows).toEqual([]);
    expect(out.errorCount).toBe(0);
  });

  it("places top-level events at depth 0", () => {
    const out = buildGanttRows([
      evt("e1", "user_message", "2026-05-31T10:00:00Z"),
      evt("e2", "assistant_message", "2026-05-31T10:00:05Z"),
    ]);
    expect(out.rows).toHaveLength(2);
    expect(out.rows.every((r) => r.depth === 0)).toBe(true);
  });

  it("increments depth for subagent work under a spawn", () => {
    const out = buildGanttRows([
      evt(
        "row-a1b2",
        "subagent_spawn",
        "2026-05-31T10:00:00Z",
        {},
        "uuid-spawn",
      ),
      sub(
        "row-c3d4",
        "tool_call",
        "2026-05-31T10:00:05Z",
        { parentUuid: "uuid-spawn" },
        "uuid-call",
      ),
    ]);
    const childRow = out.rows.find((r) => r.id === "tool_call@1");
    expect(childRow).toBeDefined();
    expect(childRow!.depth).toBe(1);
  });

  it("keeps a subagent's whole subtree at one depth", () => {
    // spawn(0) -> sidechain assistant(1) -> sidechain tool_call: the assistant
    // is not itself a spawn, so its child stays at depth 1 rather than 2.
    const out = buildGanttRows([
      evt(
        "row-a1b2",
        "subagent_spawn",
        "2026-05-31T10:00:00Z",
        {},
        "uuid-spawn",
      ),
      sub(
        "row-c3d4",
        "assistant_message",
        "2026-05-31T10:00:05Z",
        { parentUuid: "uuid-spawn" },
        "uuid-asst",
      ),
      sub(
        "row-e5f6",
        "tool_call",
        "2026-05-31T10:00:10Z",
        { parentUuid: "uuid-asst" },
        "uuid-call",
      ),
    ]);
    const asstRow = out.rows.find((r) => r.id.startsWith("assistant_message"));
    expect(asstRow!.depth).toBe(1);
    const callRow = out.rows.find((r) => r.id.startsWith("tool_call"));
    expect(callRow!.depth).toBe(1);
  });

  it("returns main-thread events to depth 0 after a spawn", () => {
    // The shape that made depth a one-way staircase: Claude's main thread is a
    // single linear parentUuid chain, so EVERY turn after a Task spawn chains
    // off it. Inheriting depth down that chain indents the rest of the session
    // forever — and, because depth is the lane key, files ordinary main-thread
    // rows into the subagent's lanes.
    const out = buildGanttRows([
      evt("row-s1", "subagent_spawn", "2026-05-31T10:00:00Z", {}, "uuid-spawn"),
      evt(
        "row-r1",
        "tool_result",
        "2026-05-31T10:00:05Z",
        { parentUuid: "uuid-spawn" },
        "uuid-result",
      ),
      evt(
        "row-u1",
        "user_message",
        "2026-05-31T10:00:10Z",
        { parentUuid: "uuid-result" },
        "uuid-user",
      ),
      evt(
        "row-a1",
        "assistant_message",
        "2026-05-31T10:00:15Z",
        { parentUuid: "uuid-user" },
        "uuid-asst",
      ),
      evt(
        "row-t1",
        "tool_call",
        "2026-05-31T10:00:20Z",
        { parentUuid: "uuid-asst" },
        "uuid-call",
      ),
    ]);
    expect(out.rows.map((r) => r.id).sort()).toEqual([
      "assistant_message@0",
      "subagent_spawn@0",
      "tool_call@0",
      "tool_result@0",
      "user_message@0",
    ]);
  });

  it("nests one level per nested spawn and clamps at MAX_DEPTH (4)", () => {
    // 8 spawns, each one the subagent work of the one before it.
    const evts: GanttEventInput[] = [
      evt("row-s0", "subagent_spawn", "2026-05-31T10:00:00Z", {}, "uuid-s0"),
    ];
    for (let i = 1; i <= 8; i++) {
      evts.push(
        sub(
          `row-s${i}`,
          "subagent_spawn",
          `2026-05-31T10:00:0${i}Z`,
          { parentUuid: `uuid-s${i - 1}` },
          `uuid-s${i}`,
        ),
      );
    }
    const out = buildGanttRows(evts);
    const depths = out.rows.map((r) => r.depth).sort((a, b) => a - b);
    expect(depths).toEqual([0, 1, 2, 3, 4]);
  });

  it("does not blow the stack on a long linear lineage", () => {
    // The walk is iterative: GANTT_MAX_DEPTH clamps the VALUE, never the
    // number of ancestors, and `buildGanttRows` asks for the LAST event first.
    // A recursive version throws `RangeError: Maximum call stack size
    // exceeded` here — inside a render-phase useMemo, which takes down the
    // route, not just the chart. Sidechain-flagged so the walk actually has to
    // traverse the chain rather than stopping at the first main-thread node.
    const evts: GanttEventInput[] = [];
    for (let i = 0; i < 20_000; i++) {
      evts.push(
        sub(
          `row-${i}`,
          "assistant_message",
          new Date(1_800_000_000_000 + i * 1000).toISOString(),
          i === 0 ? {} : { parentUuid: `uuid-${i - 1}` },
          `uuid-${i}`,
        ),
      );
    }
    expect(() => buildGanttRows(evts)).not.toThrow();
    const out = buildGanttRows(evts);
    expect(out.rows).toHaveLength(1);
    expect(out.rows[0].bars).toHaveLength(20_000);
  });

  it("falls back to the DB row id when the payload carries no uuid", () => {
    // Pre-A2 / non-Claude shape: no `payload.uuid`, `parentUuid` names a row id.
    const out = buildGanttRows([
      evt("e1", "subagent_spawn", "2026-05-31T10:00:00Z"),
      sub("e2", "tool_call", "2026-05-31T10:00:05Z", { parentUuid: "e1" }),
    ]);
    const childRow = out.rows.find((r) => r.id === "tool_call@1");
    expect(childRow).toBeDefined();
    expect(childRow!.depth).toBe(1);
  });

  it("keeps depth 0 for main-thread events whose parent is not loaded", () => {
    // Parent outside the loaded window, or across a compaction boundary.
    const out = buildGanttRows([
      evt(
        "row-a1b2",
        "tool_call",
        "2026-05-31T10:00:00Z",
        { parentUuid: "uuid-not-loaded" },
        "uuid-call",
      ),
    ]);
    expect(out.rows).toHaveLength(1);
    expect(out.rows[0].depth).toBe(0);
  });

  it("puts a subagent event whose spawn is not loaded at depth 1", () => {
    // Paged in mid-subagent: the membership flag still says this is subagent
    // work, so it must not read as main thread.
    const out = buildGanttRows([
      sub(
        "row-a1b2",
        "tool_call",
        "2026-05-31T10:00:00Z",
        { parentUuid: "uuid-not-loaded" },
        "uuid-call",
      ),
    ]);
    expect(out.rows).toHaveLength(1);
    expect(out.rows[0].depth).toBe(1);
  });

  it("terminates on cyclic and self-parented lineage", () => {
    const out = buildGanttRows([
      sub(
        "row-a1b2",
        "subagent_spawn",
        "2026-05-31T10:00:00Z",
        { parentUuid: "uuid-b" },
        "uuid-a",
      ),
      sub(
        "row-c3d4",
        "subagent_spawn",
        "2026-05-31T10:00:05Z",
        { parentUuid: "uuid-a" },
        "uuid-b",
      ),
      sub(
        "row-e5f6",
        "tool_call",
        "2026-05-31T10:00:10Z",
        { parentUuid: "uuid-self" },
        "uuid-self",
      ),
    ]);
    expect(out.rows.length).toBeGreaterThan(0);
    for (const row of out.rows) {
      expect(Number.isFinite(row.depth)).toBe(true);
      expect(row.depth).toBeGreaterThanOrEqual(0);
      expect(row.depth).toBeLessThanOrEqual(4);
    }
    // A self-parent reads as "parent unknown", which for subagent work is the
    // shallowest a sidechain row can sit.
    const selfRow = out.rows.find((r) => r.id.startsWith("tool_call"));
    expect(selfRow!.depth).toBe(1);
  });

  it("ignores lineage a non-Claude transcript never wrote", () => {
    // No `isSidechain` anywhere: the chart renders flat rather than inventing
    // nesting out of an ancestry chain that does not mean nesting.
    const out = buildGanttRows([
      evt("e1", "subagent_spawn", "2026-05-31T10:00:00Z", {}, "uuid-1"),
      evt("e2", "tool_call", "2026-05-31T10:00:05Z", { parentUuid: "uuid-1" }, "uuid-2"),
      evt("e3", "tool_result", "2026-05-31T10:00:10Z", { parentUuid: "uuid-2" }, "uuid-3"),
    ]);
    expect(out.rows.every((r) => r.depth === 0)).toBe(true);
  });

  it("flags errors on tool_denial + is_error payload", () => {
    const out = buildGanttRows([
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
    const out = buildGanttRows([
      evt("e1", "user_message", "2026-05-31T10:00:00Z"),
      evt("e2", "assistant_message", "2026-05-31T10:01:00Z"),
    ]);
    expect(out.maxMs - out.minMs).toBe(60_000);
  });
});
