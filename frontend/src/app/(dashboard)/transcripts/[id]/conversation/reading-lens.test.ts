import { describe, expect, it } from "vitest";

import type { TelemetryEvent, TelemetrySpeaker } from "@/lib/api/telemetry";

import { buildConversation, flattenConversation } from "./model";
import { applyReadingLens, emptyLensCopy, readingLensCounts } from "./reading-lens";

function ev(
  seq: number,
  type: string,
  payload: Record<string, unknown>,
  speaker?: TelemetrySpeaker,
): TelemetryEvent {
  return {
    id: `e${seq}`,
    session_id: "s1",
    seq,
    type: type as TelemetryEvent["type"],
    payload,
    occurred_at: "2026-05-30T12:00:00Z",
    ingested_at: "2026-05-30T12:00:00Z",
    ...(speaker ? { speaker } : {}),
  };
}

describe("reading lens", () => {
  it("keeps human prompts, agent prose, briefs, and spawns apart", () => {
    const model = buildConversation(
      [
        ev(1, "user_message", { _summary: true, blocks: [{ type: "text", text: "ship it" }] }, "human"),
        ev(2, "assistant_message", {
          _summary: true,
          blocks: [{ type: "text", text: "On it." }],
        }),
        ev(3, "subagent_spawn", { description: "check the tests", subagent_type: "Explore" }),
        ev(
          4,
          "user_message",
          { _summary: true, blocks: [{ type: "text", text: "Review the diff." }] },
          "parent_agent",
        ),
      ],
      { tool: "claude", groupRewinds: false },
    );
    const counts = readingLensCounts(model);
    expect(counts).toEqual({ human: 1, agent: 1, spawns: 1, briefs: 1 });

    const flat = flattenConversation(model, { showPlumbing: false }).rows;
    expect(applyReadingLens(flat, "human").rows.map((row) => row.kind)).toEqual(["prompt"]);
    expect(applyReadingLens(flat, "briefs").rows).toHaveLength(1);
    expect(applyReadingLens(flat, "agent").rows).toHaveLength(1);
    expect(applyReadingLens(flat, "spawns").rows).toHaveLength(1);
    expect(applyReadingLens(flat, "all").rows.length).toBe(flat.length);
    expect(emptyLensCopy("human", { ...counts, human: 0 })).toMatch(/agent brief/);
  });
});
