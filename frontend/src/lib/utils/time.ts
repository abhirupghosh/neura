/**
 * Lightweight relative-time helper for review comment timestamps.
 *
 * Returns short strings like "2m ago", "3h ago", "5d ago", "2mo ago",
 * "just now". Falls back to an absolute date when the input is older
 * than ~1 year. We avoid pulling in `date-fns` because the rest of the
 * frontend hand-rolls equivalents (`streamdown` + lucide are the only
 * date-touching deps today) and this is read-only, low-precision.
 */
export function formatTimeAgo(iso: string, now: Date = new Date()): string {
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return iso;
  const deltaMs = now.getTime() - ts;
  // Clamp negative deltas (clock skew) to "just now".
  if (deltaMs < 0) return "just now";

  const seconds = Math.round(deltaMs / 1000);
  if (seconds < 45) return "just now";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days}d ago`;
  const months = Math.round(days / 30);
  if (months < 12) return `${months}mo ago`;
  const years = Math.round(days / 365);
  if (years < 5) return `${years}y ago`;
  return new Date(ts).toISOString().slice(0, 10);
}
