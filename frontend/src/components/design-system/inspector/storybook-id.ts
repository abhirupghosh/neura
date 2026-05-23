/**
 * Storybook story-id derivation + Chromatic URL helpers.
 *
 * These are the *only* sanctioned ways to turn a `DSComponent` row into
 * a Storybook URL anywhere in the frontend. Three rendition sites
 * consume them today: the rendition-hero header, the rendition-hero
 * mobile fallback, and the slug-header button. Keeping the logic here
 * means a single fix propagates everywhere.
 *
 * Bug fixed by NEURA-547:
 *   Before this module, the inspector linked directly to
 *   `component.storybook_ref`, which can be:
 *     - a bare story id like `ui-button--primary` (relative — opens
 *       nowhere when rendered as an `<a href>`)
 *     - a stale localhost URL from a designer's machine
 *     - a `?path=/story/...` Storybook URL
 *     - null
 *   Normalising at this layer lets the UI always compose a working
 *   absolute URL against the configured Chromatic base.
 */

import type { DSComponent } from "@/lib/design-system/types";

/**
 * Map a component's `component_path` to a best-effort Storybook story id.
 *
 * Examples:
 *   "components/ui/button.tsx"              -> "ui-button--primary"
 *   "src/components/ui/badge.tsx"           -> "ui-badge--primary"
 *   "src/stories/blocks/card-grid.stories.tsx" -> "blocks-card-grid--primary"
 *
 * The Chromatic iframe URL pattern is:
 *   `${storybookUrl}/iframe.html?id=${storyId}&viewMode=story`
 *
 * If we can't derive a sensible id (no path / unrecognized shape), return
 * null so the caller can render the fallback notice.
 */
export function deriveStoryId(componentPath: string | null | undefined): string | null {
  if (!componentPath) return null;

  // Normalize and strip well-known prefixes / suffixes.
  let p = componentPath.trim();
  p = p.replace(/^\.\//, "");
  p = p.replace(/^src\//, "");
  p = p.replace(/^components\//, "");
  p = p.replace(/\.stories\.(t|j)sx?$/, "");
  p = p.replace(/\.(t|j)sx?$/, "");

  if (!p) return null;

  // Convert path segments into a kebab id: ui/button -> ui-button.
  // Also normalize underscores and camelCase to kebab.
  const segments = p.split("/").filter(Boolean);
  if (segments.length === 0) return null;

  const kebab = segments
    .map((seg) =>
      seg
        .replace(/[_\s]+/g, "-")
        .replace(/([a-z0-9])([A-Z])/g, "$1-$2")
        .toLowerCase(),
    )
    .join("-");

  // Default story name (Storybook CSF default export).
  return `${kebab}--primary`;
}

/**
 * Lowercase + trim a bare Storybook story id so two equivalent inputs
 * (`UI-Button--Primary` vs `ui-button--primary`) collapse to a single
 * canonical form before they hit the URL.
 */
function normaliseBareId(id: string): string | null {
  const trimmed = id.trim();
  if (!trimmed) return null;
  // A bare id must contain the `--` separator that Storybook uses
  // between component title and story name.
  if (!trimmed.includes("--")) return null;
  // Reject URL-shaped inputs (relative query strings, fragments, paths).
  // Callers like `resolveStoryId` should hand these to the URL parser
  // path or fall through to `deriveStoryId` — encoding `?path=/story/...`
  // into `iframe.html?id=...` produces a broken iframe URL.
  if (/[?/=&#]/.test(trimmed)) return null;
  return trimmed.toLowerCase();
}

/**
 * Resolve a `DSComponent` row to a normalised Storybook story id.
 *
 * Supported `storybook_ref` shapes:
 *   1. Absolute URL with `?path=/story/<id>` (Chromatic's canonical
 *      "Open in new tab" link).
 *   2. Absolute URL with `?id=<id>` (Storybook's iframe link).
 *   3. Bare story id like `ui-button--primary`.
 *   4. null / undefined / empty — falls back to {@link deriveStoryId}
 *      against `component.component_path`.
 *
 * Returns `null` only when none of the above produce an id. Callers
 * should render the Open-in-Storybook affordances disabled with a
 * tooltip in that case (see rendition-hero / slug-header).
 */
export function resolveStoryId(component: DSComponent): string | null {
  const ref = component.storybook_ref;
  if (ref && ref.trim()) {
    const raw = ref.trim();
    // Try URL parsing first — handles both Chromatic `?path=` and
    // Storybook `?id=` variants on absolute URLs.
    try {
      const u = new URL(raw);
      const fromParams = extractStoryIdFromSearchParams(u.searchParams);
      if (fromParams) return fromParams;
      // URL parsed but had no recognisable story param — fall through
      // to the path-derivation fallback rather than returning the URL
      // as-is, which would never be a valid id.
    } catch {
      // Not an absolute URL — could be a relative query string like
      // `?path=/story/ui-button--primary` (a documented `storybook_ref`
      // shape) or a bare story id like `ui-button--primary`.
      if (raw.startsWith("?")) {
        try {
          const params = new URLSearchParams(raw.slice(1));
          const fromParams = extractStoryIdFromSearchParams(params);
          if (fromParams) return fromParams;
        } catch {
          // Fall through.
        }
      } else {
        const bare = normaliseBareId(raw);
        if (bare) return bare;
      }
    }
  }
  return deriveStoryId(component.component_path);
}

function extractStoryIdFromSearchParams(
  params: URLSearchParams,
): string | null {
  const path = params.get("path");
  if (path) {
    const parts = path.split("/").filter(Boolean);
    const last = parts[parts.length - 1];
    if (last) {
      const normalised = normaliseBareId(last);
      if (normalised) return normalised;
    }
  }
  const id = params.get("id");
  if (id) {
    const normalised = normaliseBareId(id);
    if (normalised) return normalised;
  }
  return null;
}

/**
 * Build the Storybook iframe URL used by the in-app live-rendition
 * iframe and the embedded `StorybookResourceTab`.
 *
 *   `${base}/iframe.html?id=${storyId}&viewMode=story`
 *
 * Returns null when either input is missing. Strips trailing slashes
 * from `base` so callers don't double-encode `//iframe.html`.
 */
export function buildStorybookIframeUrl(
  storybookUrl: string | null | undefined,
  storyId: string | null | undefined,
): string | null {
  if (!storybookUrl || !storyId) return null;
  const base = stripIframeSuffix(storybookUrl).replace(/\/+$/, "");
  return `${base}/iframe.html?id=${encodeURIComponent(storyId)}&viewMode=story`;
}

/**
 * Build the **canonical** Chromatic / Storybook URL — the "Open in
 * Chromatic" secondary action. This is the user-facing docs view, not
 * the bare iframe.
 *
 *   `${base}?path=/story/${storyId}`
 *
 * Handles three input variants for `base`:
 *   - `https://host/iframe.html?...` — the iframe href, trimmed back
 *     to the host root before composing.
 *   - `https://host/` — the bare Chromatic root.
 *   - `https://host` — no trailing slash.
 *
 * Returns null when either input is missing.
 */
export function buildStorybookCanonicalUrl(
  storybookUrl: string | null | undefined,
  storyId: string | null | undefined,
): string | null {
  if (!storybookUrl || !storyId) return null;
  const base = stripIframeSuffix(storybookUrl).replace(/\/+$/, "");
  return `${base}/?path=/story/${encodeURIComponent(storyId)}`;
}

/**
 * If the configured base already points at an `iframe.html` (which is
 * what Chromatic returns from its share menu), trim it back to the
 * site root so we can re-compose either an iframe or canonical URL on
 * top.
 */
function stripIframeSuffix(base: string): string {
  return base.replace(/\/iframe\.html.*$/i, "");
}
