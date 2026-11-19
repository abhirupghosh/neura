/** Default post-login landing when ``next`` is missing or unsafe. */
export const DEFAULT_AFTER_LOGIN = "/projects";

/**
 * Same-origin relative path only. Rejects protocol-relative URLs, open
 * redirects, and bouncing back to ``/login``.
 */
export function safeNextPath(raw: string | null | undefined): string {
  if (!raw) return DEFAULT_AFTER_LOGIN;
  const value = raw.trim();
  if (!value.startsWith("/")) return DEFAULT_AFTER_LOGIN;
  if (value.startsWith("//") || value.startsWith("/\\")) return DEFAULT_AFTER_LOGIN;
  if (value.includes("://") || value.includes("\\")) return DEFAULT_AFTER_LOGIN;
  if (/[\u0000-\u001f\u007f]/.test(value)) return DEFAULT_AFTER_LOGIN;
  const pathOnly = value.split(/[?#]/, 1)[0] ?? value;
  if (pathOnly === "/login") return DEFAULT_AFTER_LOGIN;
  return value;
}

/**
 * Post-login destination. ``next`` is path+search; ``identity_pending`` and
 * ``github_user_pending`` live in the hash (never sent to the server) and
 * must be kept so Settings can POST the matching ``/complete``.
 */
export function destinationAfterLogin(search: string, hash: string): string {
  const raw = search.startsWith("?") ? search.slice(1) : search;
  const next = safeNextPath(new URLSearchParams(raw).get("next"));
  if (hash.includes("identity_pending=") || hash.includes("github_user_pending=")) {
    const fragment = hash.startsWith("#") ? hash : `#${hash}`;
    return `${next}${fragment}`;
  }
  return next;
}
