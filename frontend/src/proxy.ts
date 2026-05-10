import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { getSessionCookie } from "better-auth/cookies";

export function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl;
  const isLoginPage = pathname === "/login";
  const isAuthApi = pathname.startsWith("/api/auth");
  const isOAuthCallbackPage =
    pathname === "/settings/slack/callback" || pathname === "/settings/linear/callback";

  // Allow external-facing routes through without auth (webhooks, OAuth redirects, health).
  if (
    isAuthApi ||
    isOAuthCallbackPage ||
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
    return NextResponse.redirect(new URL("/memories", request.url));
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
