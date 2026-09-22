/**
 * Shared utilities for the four analytics presets. Kept tiny — the
 * presets are mostly composition; the real work happens in the chart
 * library + telemetry-agg hooks.
 */

import { resolveWindow, type ComposerState, type Window } from "@/lib/composer";

/**
 * Resolve a composer state's `from` / `to` window with a configurable
 * `now` for testability. Re-exported here so each preset doesn't
 * import composer.ts directly.
 */
export function windowToParams(window: Window, now?: Date) {
  return resolveWindow(window, now ?? new Date());
}

/**
 * Translate the composer's bucket grain into the literal the
 * `/api/telemetry/agg/*` endpoints accept. Identity today but keeps
 * the call site stable if we later introduce a `minute` grain.
 */
export function bucketParam(state: ComposerState) {
  return state.bucket;
}

/**
 * Common props passed from the analytics page to every preset.
 * Centralizing the shape keeps the page → preset wiring legible.
 */
export interface PresetProps {
  state: ComposerState;
  /** When the user clicks a chart segment, mutate the URL via this. */
  onDrilldown?: (mut: Partial<ComposerState>) => void;
}

// ---------------------------------------------------------------------------
// Scope honesty
// ---------------------------------------------------------------------------

/**
 * One-line statement of what the numbers below actually cover.
 *
 * Rendered ONCE by the analytics page, directly above the active
 * preset, so all four presets inherit it and none of them can print a
 * second copy. It used to live inside `per-engineer-coaching`, which
 * left the other three saying nothing about scope at all while still
 * drawing self-scoped rows under team-shaped headings.
 *
 * `null` for an admin: their view really is org-wide, so the note
 * would be false rather than merely redundant.
 */
export function ScopeNote({ canReadOrg }: { canReadOrg: boolean }) {
  if (canReadOrg) return null;
  return (
    <p className="mb-3 text-xs text-muted-foreground [text-wrap:pretty]">
      Showing your sessions. Org comparison requires an admin role.
    </p>
  );
}

/**
 * Small "You" badge beside a chart heading whose rows are self-scoped.
 *
 * Replaces the `" (you)"` string suffixes the three chart presets each
 * appended by hand. A chip reads as metadata about the series; a
 * parenthetical glued to the end of a heading read as part of the
 * metric's name ("Active sessions per day (you)").
 */
export function ScopeChip() {
  return (
    <span className="ml-1.5 inline-flex shrink-0 items-center rounded-full border px-1.5 align-middle text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
      You
    </span>
  );
}
