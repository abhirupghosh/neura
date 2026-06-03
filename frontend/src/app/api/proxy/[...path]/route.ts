/**
 * Server-side proxy that forwards API requests to the FastAPI backend,
 * injecting the API_AUTH_TOKEN header so the secret never reaches the browser.
 *
 * Client code calls  /api/proxy/tasks  →  this handler  →  BACKEND_URL/api/tasks
 */
import crypto from "crypto";
import { NextRequest, NextResponse } from "next/server";
import { getSession } from "@/lib/auth/server";

const BACKEND_URL = process.env.BACKEND_URL || "http://127.0.0.1:7892";
const OAUTH_BACKEND_URL = process.env.OAUTH_BACKEND_URL || BACKEND_URL;
const API_AUTH_TOKEN = process.env.API_AUTH_TOKEN || "";
const BACKEND_MEASUREMENT_HEADERS = [
  "x-neura-row-count",
  "x-neura-serialized-bytes",
  "x-neura-elapsed-ms",
  "x-neura-projection-mode",
  "x-neura-cursor-present",
];
const PROXY_BACKEND_ROUTE_HEADER = "x-neura-proxy-backend-route";
// FastAPI routes that require a trailing slash emit a 307 redirect; add the
// slash proactively for known POST-only collection endpoints to avoid the
// round-trip. Extend this list if other routes exhibit the same pattern.
const TRAILING_SLASH_POSTS = new Set(["/api/projects"]);
const BACKEND_PROXY_PATHS = new Set(["entities", "meetings", "onboarding", "prs"]);

/**
 * HMAC-sign the user ID so the backend can verify the proxy is the source.
 * Uses API_AUTH_TOKEN as the signing key — never exposed to the browser.
 */
function signUserId(userId: string): string {
  const key = API_AUTH_TOKEN || "no-auth-token";
  return crypto.createHmac("sha256", key).update(userId).digest("hex");
}

function classifyBackendRoute(baseUrl: string): "local" | "private" | "public" {
  try {
    const hostname = new URL(baseUrl).hostname;
    if (hostname === "localhost" || hostname === "127.0.0.1" || hostname === "::1") {
      return "local";
    }
    if (hostname.endsWith(".railway.internal")) {
      return "private";
    }
  } catch {
    return "public";
  }
  return "public";
}

function buildProxyResponseHeaders(
  backendRes: Response,
  proxyBackendRoute: string
): Headers {
  const headers = new Headers({
    "Content-Type": backendRes.headers.get("content-type") || "application/json",
    [PROXY_BACKEND_ROUTE_HEADER]: proxyBackendRoute,
  });
  for (const name of BACKEND_MEASUREMENT_HEADERS) {
    const value = backendRes.headers.get(name);
    if (value) {
      headers.set(name, value);
    }
  }
  return headers;
}

async function handler(
  req: NextRequest,
  { params }: { params: Promise<{ path: string[] }> }
): Promise<NextResponse> {
  const { path } = await params;
  const proxyPrefix = "/api/proxy";
  // The reverse-link helper `GET /api/proxy/linear/{identifier}/prs` lives on
  // the admin-orchestration router (prefix `/api`), so it ends up at
  // `/api/proxy/linear/.../prs` on the backend. Route it under the `/api/proxy`
  // backend prefix WITHOUT promoting all of `linear` (that would clobber the
  // many `/api/linear/...` non-proxy routes on `linear_router`).
  const isLinearPRsLookup = path[0] === "linear" && path[2] === "prs";
  const useProxyBackendPrefix =
    BACKEND_PROXY_PATHS.has(path[0] ?? "") || isLinearPRsLookup;
  const backendPrefix = useProxyBackendPrefix ? "/api/proxy" : "/api";
  let backendPath = `${backendPrefix}${req.nextUrl.pathname.slice(proxyPrefix.length)}`;
  if (req.method === "POST" && TRAILING_SLASH_POSTS.has(backendPath)) {
    backendPath = `${backendPath}/`;
  }
  const isOAuthProxy =
    path.length >= 3 &&
    ((path[0] === "linear" && path[1] === "oauth") ||
      (path[0] === "github" && path[1] === "oauth"));
  const backendBaseUrl = isOAuthProxy ? OAUTH_BACKEND_URL : BACKEND_URL;
  const proxyBackendRoute = isOAuthProxy
    ? `oauth-${classifyBackendRoute(backendBaseUrl)}`
    : classifyBackendRoute(backendBaseUrl);
  const url = new URL(backendPath, backendBaseUrl);
  const requestUrl = new URL(req.url);
  const forwardedHost =
    req.headers.get("x-forwarded-host") || req.headers.get("host") || requestUrl.host;
  const forwardedProto =
    req.headers.get("x-forwarded-proto") || requestUrl.protocol.replace(":", "");

  // Forward query string
  req.nextUrl.searchParams.forEach((value, key) => {
    url.searchParams.set(key, value);
  });

  const incomingContentType = req.headers.get("content-type") || "application/json";
  const isMultipart = incomingContentType.toLowerCase().startsWith("multipart/");
  const headers: Record<string, string> = {
    "Content-Type": incomingContentType,
  };

  if (API_AUTH_TOKEN) {
    headers["Authorization"] = `Bearer ${API_AUTH_TOKEN}`;
  }

  // Preserve the frontend origin context for backend redirects and allowlists.
  headers["X-Forwarded-Host"] = forwardedHost;
  headers["X-Forwarded-Proto"] = forwardedProto;
  const clientOrigin = req.headers.get("origin");
  if (clientOrigin) {
    headers["Origin"] = clientOrigin;
  }
  const referer = req.headers.get("referer");
  if (referer) {
    headers["Referer"] = referer;
  }

  // Forward authenticated user ID from Better Auth session with HMAC signature
  // so the backend can verify this header came from the trusted proxy.
  const session = await getSession(req.headers);
  const userId = session?.user?.id;
  if (userId) {
    headers["X-User-Id"] = userId;
    headers["X-User-Id-Signature"] = signUserId(userId);
    // Forward user context so the backend can build a user object
    // without hitting the legacy users table.
    if (session?.user?.email) headers["X-User-Email"] = session.user.email;
    if (session?.user?.name) headers["X-User-Name"] = session.user.name;
    if (session?.user?.role) headers["X-User-Role"] = session.user.role;
    if (typeof session?.user?.isActive === "boolean") {
      headers["X-User-Is-Active"] = session.user.isActive ? "true" : "false";
    }
  }

  // Forward the request body for non-GET methods. For multipart uploads we
  // must preserve the raw bytes (and the boundary in Content-Type) so the
  // backend can parse the binary payload — text decoding would corrupt it.
  let body: BodyInit | null = null;
  if (req.method !== "GET" && req.method !== "HEAD") {
    if (isMultipart) {
      body = await req.arrayBuffer();
    } else {
      body = await req.text();
    }
  }

  // OAuth callback routes return redirects that must reach the browser.
  // Without "manual", fetch follows the redirect server-side (no auth
  // cookies) and the user lands on a login page instead.
  const isOAuthCallback = isOAuthProxy && path[path.length - 1] === "callback";

  try {
    const backendRes = await fetch(url.toString(), {
      method: req.method,
      headers,
      body,
      cache: "no-store",
      redirect: isOAuthCallback ? "manual" : "follow",
    });

    // Pass backend redirects through to the browser (OAuth callbacks only).
    // Validate the Location origin to prevent open redirects.
    if (isOAuthCallback && backendRes.status >= 300 && backendRes.status < 400) {
      const location = backendRes.headers.get("location");
      const appUrl = process.env.NEXT_PUBLIC_APP_URL;
      if (!appUrl) {
        return NextResponse.json(
          { error: "NEXT_PUBLIC_APP_URL is required for OAuth redirects" },
          { status: 500 }
        );
      }
      const allowedOrigins = [appUrl];
      let parsedOrigin: string | null = null;
      try {
        parsedOrigin = new URL(location ?? "").origin;
      } catch {
        /* invalid URL — leave null */
      }
      if (
        parsedOrigin &&
        allowedOrigins.some((o) => {
          try {
            return new URL(o).origin === parsedOrigin;
          } catch {
            return false;
          }
        })
      ) {
        return NextResponse.redirect(location!, backendRes.status);
      }
      // Origin not in allowlist — return an explicit error instead of
      // falling through to a broken 302 with no Location header.
      return NextResponse.json({ error: "Redirect origin not allowed" }, { status: 403 });
    }

    // For SSE streams, pipe through directly
    if (backendRes.headers.get("content-type")?.includes("text/event-stream")) {
      return new NextResponse(backendRes.body, {
        status: backendRes.status,
        headers: {
          "Content-Type": "text/event-stream",
          "Cache-Control": "no-cache",
          Connection: "keep-alive",
          "X-Accel-Buffering": "no",
          [PROXY_BACKEND_ROUTE_HEADER]: proxyBackendRoute,
        },
      });
    }

    // For 204 No Content, return empty body
    if (backendRes.status === 204) {
      return new NextResponse(null, {
        status: 204,
        headers: buildProxyResponseHeaders(backendRes, proxyBackendRoute),
      });
    }

    const data = await backendRes.text();
    return new NextResponse(data, {
      status: backendRes.status,
      headers: buildProxyResponseHeaders(backendRes, proxyBackendRoute),
    });
  } catch (err) {
    console.error("[proxy] Backend request failed:", err);
    return NextResponse.json(
      { error: "Backend unavailable" },
      { status: 502, headers: { [PROXY_BACKEND_ROUTE_HEADER]: proxyBackendRoute } }
    );
  }
}

export const GET = handler;
export const POST = handler;
export const PUT = handler;
export const DELETE = handler;
export const PATCH = handler;
