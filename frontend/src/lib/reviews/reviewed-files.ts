/**
 * Per-file "Reviewed" marks for the Code tab, kept in this browser only
 * (localStorage, no backend). Keyed by repo, PR and head SHA so a new push
 * starts clean. Every storage access is guarded: private windows and blocked
 * storage fall back to in-memory state.
 */
const PREFIX = "neura.reviews.reviewed-files.v1";

export function reviewedFilesKey(repo: string, prNumber: number, headSha: string | null): string {
  return `${PREFIX}:${repo.toLowerCase()}#${prNumber}@${headSha ?? "unknown"}`;
}

export function loadReviewedFiles(key: string): Set<string> {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return new Set();
    const parsed: unknown = JSON.parse(raw);
    return new Set(Array.isArray(parsed) ? parsed.filter((v) => typeof v === "string") : []);
  } catch {
    return new Set();
  }
}

export function saveReviewedFiles(key: string, files: ReadonlySet<string>): void {
  try {
    if (files.size === 0) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, JSON.stringify([...files].sort()));
  } catch {
    // Storage unavailable: the marks live for this page view only.
  }
}
