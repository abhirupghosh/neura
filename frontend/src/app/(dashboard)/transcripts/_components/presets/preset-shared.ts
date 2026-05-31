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
