import type { TelemetrySessionTurn } from "@/lib/api/telemetry";

/** The rail is hidden until there is something to move between. */
export const MIN_RAIL_TURNS = 2;

/** How many turn pages the rail will walk before it stops asking. */
export const TURN_PAGE_CAP = 20;

/**
 * The human turn that owns `visibleSeq`.
 *
 * A turn stays current from its own seq up to, but not including, the next
 * turn's seq. Content between two prompts keeps the earlier tick lit.
 * Before the first turn, nothing is current.
 */
export function humanTurnIndexAtSeq(
  turns: readonly { seq: number }[],
  visibleSeq: number | null,
): number | null {
  if (visibleSeq === null || turns.length === 0) return null;
  let current: number | null = null;
  for (let index = 0; index < turns.length; index += 1) {
    if (turns[index].seq <= visibleSeq) current = index;
    else break;
  }
  return current;
}

/** Even spacing along the rail, 0 at the first tick and 100 at the last. */
export function minimapTickTopPercent(index: number, count: number): number {
  if (count <= 1) return 0;
  const clamped = Math.max(0, Math.min(index, count - 1));
  return (clamped / (count - 1)) * 100;
}

/**
 * Hover fisheye. The tick under the pointer is full width, the next ones
 * about 2/3 and 0.4, and the rest stay at a third.
 */
export function minimapTickScale(distance: number | null): number {
  if (distance === 0) return 1;
  if (distance === 1) return 2 / 3;
  if (distance === 2) return 0.4;
  return 1 / 3;
}

/** `parent_agent` briefs are transcript text, not rail ticks. */
export function railTurns(turns: readonly TelemetrySessionTurn[]): TelemetrySessionTurn[] {
  return turns.filter((turn) => turn.speaker === "human");
}
