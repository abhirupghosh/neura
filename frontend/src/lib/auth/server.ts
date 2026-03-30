/**
 * Better Auth server-side helpers for the Next.js frontend.
 *
 * Auth is handled by the standalone Better Auth server (auth-server/).
 * The Next.js frontend proxies /api/auth/* requests to it, making cookies
 * first-party. This module provides server-side session verification by
 * calling the auth server's get-session endpoint.
 */

// AUTH_SERVER_URL is a full URL (e.g. https://neura-auth.up.railway.app).
// BETTER_AUTH_URL is a bare hostname (no protocol) — normalize it.
const AUTH_SERVER_URL =
  process.env.AUTH_SERVER_URL ||
  (process.env.BETTER_AUTH_URL
    ? `https://${process.env.BETTER_AUTH_URL}`
    : null) ||
  "http://localhost:4000";

export interface AuthUser {
  id: string;
  name: string;
  email: string;
  role?: string;
  agentSlot?: string;
  isActive?: boolean;
}

export interface AuthSession {
  session: {
    id: string;
    token: string;
    userId: string;
    expiresAt: string;
  };
  user: AuthUser;
}

/**
 * Verify a session by forwarding cookies to the auth server's get-session
 * endpoint. Use this in server components, API routes, and the proxy route.
 */
export async function getSession(
  headers: Headers
): Promise<AuthSession | null> {
  try {
    const cookie = headers.get("cookie");
    if (!cookie) return null;

    const res = await fetch(`${AUTH_SERVER_URL}/api/auth/get-session`, {
      headers: { cookie },
    });

    if (!res.ok) return null;

    const data = await res.json();
    if (!data?.session || !data?.user) return null;

    return data as AuthSession;
  } catch {
    return null;
  }
}
