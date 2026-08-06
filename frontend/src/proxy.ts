import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { getSessionCookie } from "better-auth/cookies";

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
    pathname === "/health"
  ) {
    return NextResponse.next();
  }

  // Optimistic cookie check — full session validation happens server-side in
  // the proxy route and in page-level checks.
  const sessionCookie = getSessionCookie(request);
  const isLoggedIn = !!sessionCookie;

  if (!isLoggedIn && !isLoginPage) {
    return NextResponse.redirect(new URL("/login", request.url));
  }

  if (isLoggedIn && isLoginPage) {
    return NextResponse.redirect(new URL("/projects", request.url));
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
