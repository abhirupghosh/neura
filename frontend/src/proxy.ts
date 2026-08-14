import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { getSessionCookie } from "better-auth/cookies";
import { safeNextPath } from "@/lib/auth/safe-next";

/** Provider→us hops. Route handlers already allow these anonymously. */
function isAnonymousOAuthCallback(pathname: string): boolean {
  return (
    pathname === "/api/proxy/identities/github/callback" ||
    pathname === "/api/proxy/identities/slack/callback" ||
    pathname === "/api/proxy/github/oauth/callback" ||
    pathname === "/api/proxy/linear/oauth/callback"
  );
}

export function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl;
  const isLoginPage = pathname === "/login";
  const isAuthApi = pathname.startsWith("/api/auth");

  // Public static assets under /public (brand flowers, fonts, etc.). Matcher
  // also excludes these; keep an explicit allow so login can load images.
  if (
    pathname.startsWith("/brand/") ||
    pathname.startsWith("/fonts/") ||
    /\.(?:svg|png|jpg|jpeg|gif|webp|ico|woff2?)$/i.test(pathname)
  ) {
    return NextResponse.next();
  }

  // Allow external-facing routes through without auth (webhooks, Slack events, health).
  if (
    isAuthApi ||
    pathname.startsWith("/webhook/") ||
    pathname.startsWith("/slack/") ||
    pathname === "/health" ||
    isAnonymousOAuthCallback(pathname)
  ) {
    return NextResponse.next();
  }

  // Optimistic cookie check — full session validation happens server-side in
  // the proxy route and in page-level checks.
  const sessionCookie = getSessionCookie(request);
  const isLoggedIn = !!sessionCookie;

  if (!isLoggedIn && !isLoginPage) {
    const login = new URL("/login", request.url);
    login.searchParams.set("next", safeNextPath(`${pathname}${request.nextUrl.search}`));
    return NextResponse.redirect(login);
  }

  if (isLoggedIn && isLoginPage) {
    const next = safeNextPath(request.nextUrl.searchParams.get("next"));
    return NextResponse.redirect(new URL(next, request.url));
  }

  return NextResponse.next();
}

export const config = {
  // Skip Next internals, favicon, and public static brand/font assets.
  // Without this, unauthenticated /login loads HTML but /brand/*.svg redirects
  // to /login (307) → broken-image placeholders on the auth page.
  matcher: [
    "/((?!_next/static|_next/image|favicon.ico|brand/|fonts/|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico|woff2?)$).*)",
  ],
};
