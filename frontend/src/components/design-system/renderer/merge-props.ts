/**
 * Compose the effective props for a rendered component by merging
 * `default_props` (from the component base row) with `props_override`
 * (from the `section_components` junction). Override wins on key
 * collision; null/undefined values are skipped so they don't blank
 * out a legitimate default.
 *
 * Pure / synchronous / no React imports — keeps unit tests cheap.
 */
export function mergeProps(
  defaults: Record<string, unknown> | null | undefined,
  override: Record<string, unknown> | null | undefined,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  if (defaults) {
    for (const [k, v] of Object.entries(defaults)) {
      if (v !== undefined && v !== null) out[k] = v;
    }
  }
  if (override) {
    for (const [k, v] of Object.entries(override)) {
      if (v !== undefined && v !== null) out[k] = v;
    }
  }
  return out;
}
