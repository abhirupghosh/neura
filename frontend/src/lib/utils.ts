import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/**
 * Custom font-size utilities declared in the `@theme` block of
 * `src/app/globals.css` (each a `--text-<name>` size token). tailwind-merge's
 * stock config has no knowledge of these, so it misclassifies every one as a
 * text COLOR. Registering every custom font-size class in the built-in
 * `font-size` group keeps sizes and colors in separate groups.
 */
const FONT_SIZE_UTILITIES = [
  "display",
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "body-lg",
  "body",
  "body-sm",
  "label",
  "caption",
  "overline",
  "link",
  "link-body",
] as const;

const twMerge = extendTailwindMerge({
  extend: {
    classGroups: {
      "font-size": [{ text: [...FONT_SIZE_UTILITIES] }],
    },
  },
});

/** Standard shadcn-style class merger (platform font-size class-group aware). */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

/**
 * Format a byte count as a human-readable string (e.g. "1.2 MB").
 */
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < units.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }
  return `${value.toFixed(value >= 10 || unitIndex === 0 ? 0 : 1)} ${units[unitIndex]}`;
}
