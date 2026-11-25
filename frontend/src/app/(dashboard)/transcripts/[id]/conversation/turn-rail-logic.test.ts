import { describe, expect, it } from "vitest";

import type { TelemetrySessionTurn } from "@/lib/api/telemetry";

import {
  MIN_RAIL_TURNS,
  humanTurnIndexAtSeq,
  minimapTickScale,
  minimapTickTopPercent,
  railTurns,
} from "./turn-rail-logic";

function turn(
  seq: number,
  speaker: TelemetrySessionTurn["speaker"] = "human",
): TelemetrySessionTurn {
  return {
    seq,
    occurred_at: "2026-06-02T12:00:00Z",
    speaker,
    text: `turn ${seq}`,
    assistant_text: null,
  };
}

describe("turn rail geometry", () => {
  const turns = [{ seq: 1 }, { seq: 11 }, { seq: 21 }];

  it("keeps a turn current until the next turn's seq", () => {
    expect(humanTurnIndexAtSeq(turns, null)).toBeNull();
    expect(humanTurnIndexAtSeq([], 10)).toBeNull();
    expect(humanTurnIndexAtSeq(turns, 0)).toBeNull();
    expect(humanTurnIndexAtSeq(turns, 1)).toBe(0);
    expect(humanTurnIndexAtSeq(turns, 10)).toBe(0);
    expect(humanTurnIndexAtSeq(turns, 11)).toBe(1);
    expect(humanTurnIndexAtSeq(turns, 20)).toBe(1);
    expect(humanTurnIndexAtSeq(turns, 21)).toBe(2);
    expect(humanTurnIndexAtSeq(turns, 80)).toBe(2);
  });

  it("spaces ticks evenly and fisheyes the pointer's neighbours", () => {
    expect(MIN_RAIL_TURNS).toBe(2);
    expect(minimapTickTopPercent(0, 1)).toBe(0);
    expect(minimapTickTopPercent(0, 5)).toBe(0);
    expect(minimapTickTopPercent(2, 5)).toBe(50);
    expect(minimapTickTopPercent(4, 5)).toBe(100);

    expect(minimapTickScale(null)).toBeCloseTo(1 / 3);
    expect(minimapTickScale(0)).toBe(1);
    expect(minimapTickScale(1)).toBeCloseTo(2 / 3);
    expect(minimapTickScale(2)).toBe(0.4);
    expect(minimapTickScale(3)).toBeCloseTo(1 / 3);
  });

  it("drops parent_agent briefs from the rail", () => {
    const kept = railTurns([turn(1), turn(2, "parent_agent"), turn(3, "assistant")]);
    expect(kept.map((item) => item.seq)).toEqual([1]);
  });
});
