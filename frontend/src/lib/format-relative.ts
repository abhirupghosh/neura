/**
 * Short relative time labels shared across dashboard lists.
 * "5m ago", "in 3h", "2d ago", or a locale date for older values.
 */
export function formatRelative(date: Date): string {
  const diffMs = Date.now() - date.getTime();
  const past = diffMs >= 0;
  const abs = Math.abs(diffMs);
  const minutes = Math.floor(abs / (1000 * 60));
  if (minutes < 1) return past ? "just now" : "in a moment";
  if (minutes < 60) return past ? `${minutes}m ago` : `in ${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return past ? `${hours}h ago` : `in ${hours}h`;
  const days = Math.floor(hours / 24);
  if (days < 7) return past ? `${days}d ago` : `in ${days}d`;
  return date.toLocaleDateString();
}
