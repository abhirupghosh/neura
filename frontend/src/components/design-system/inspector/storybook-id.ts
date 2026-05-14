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

export function buildStorybookIframeUrl(
  storybookUrl: string | null | undefined,
  storyId: string | null | undefined,
): string | null {
  if (!storybookUrl || !storyId) return null;
  const base = storybookUrl.replace(/\/+$/, "");
  return `${base}/iframe.html?id=${encodeURIComponent(storyId)}&viewMode=story`;
}
