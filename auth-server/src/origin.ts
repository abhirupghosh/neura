// Frontend origins that are allowed to call the auth server.
// In production, the Next.js frontend reverse-proxies /api/auth/* here.
export const trustedOrigins = [
  process.env.FRONTEND_URL || "http://localhost:7891",
  "https://neura.abhirupghosh.com",
  "https://*.up.railway.app",
  "https://*.railway.app",
  "https://*.abhirupghosh.com",
  "http://localhost:3000",
  "http://localhost:7891",
];

/**
 * Check if a candidate origin matches any trusted origin pattern.
 * Supports wildcard subdomains and multi-label Railway preview hosts.
 */
export function isTrustedOrigin(candidate: string, origins: string[]): boolean {
  for (const pattern of origins) {
    if (pattern.includes("*")) {
      const escaped = pattern
        .replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
        .replace("\\*", "[^/]+");
      if (new RegExp(`^${escaped}$`).test(candidate)) return true;
      continue;
    }

    if (candidate === pattern) return true;
  }

  return false;
}

export function getMagicLinkFrontendOrigin(
  magicLinkUrl: string,
  fallbackOrigin: string,
  origins: string[]
): string {
  try {
    const parsed = new URL(magicLinkUrl);
    const callbackURL =
      parsed.searchParams.get("callbackURL") ||
      parsed.searchParams.get("callbackUrl") ||
      "";

    if (callbackURL) {
      const callback = new URL(callbackURL);
      if (isTrustedOrigin(callback.origin, origins)) {
        return callback.origin;
      }
    }
  } catch {
    // Relative callback URLs fall back to the forwarded origin below.
  }

  if (fallbackOrigin && isTrustedOrigin(fallbackOrigin, origins)) {
    return fallbackOrigin;
  }

  return "";
}
