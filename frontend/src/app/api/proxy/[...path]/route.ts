/**
 * Server-side proxy that forwards API requests to the FastAPI backend,
 * injecting the API_AUTH_TOKEN header so the secret never reaches the browser.
 *
 * Client code calls  /api/proxy/tasks  →  this handler  →  BACKEND_URL/api/tasks
 *
 * ## This route is an authentication boundary
 *
 * The proxy holds `API_AUTH_TOKEN` — the shared bearer the backend accepts for
 * every `/api/*` read. Anything this handler forwards is therefore
 * *pre-authenticated to the backend*, whoever asked for it. Without a gate
 * here, `curl https://neura.abhirupghosh.com/api/proxy/<anything>` reads the
 * dashboard's data with no cookie at all: not a backend bug (the backend saw a
 * valid shared token) but a hole punched straight through it.
 *
 * So: **a valid Better Auth session is required before anything is
 * forwarded.** No session → 401, returned without contacting the backend, so
 * anonymous traffic also stops burning the shared token's rate-limit bucket.
 *
 * ### The one anonymous exception
 *
 * OAuth *callbacks* (`/api/proxy/{github,linear}/oauth/.../callback`) are
 * top-level browser redirects arriving from the provider, not dashboard
 * fetches. They are allowed through unauthenticated because a
 * `SameSite` policy change would otherwise silently break account linking,
 * and they are the wrong shape to leak anything: no PII is returned (the
 * backend answers with a redirect), the `code`/`state` pair is the provider's
 * own CSRF protection, and the redirect target is origin-validated below.
 * Every other path — including every `/api/*` read that returns customer or
 * lead data — requires the session.
 */
import crypto from "crypto";
import { NextRequest, NextResponse } from "next/server";
import { getSession, type AuthSession } from "@/lib/auth/server";

const BACKEND_URL = process.env.BACKEND_URL || "http://127.0.0.1:7892";
const OAUTH_BACKEND_URL = process.env.OAUTH_BACKEND_URL || BACKEND_URL;
const API_AUTH_TOKEN = process.env.API_AUTH_TOKEN || "";
// Dedicated key for X-User-Id-Signature. Falls back to API_AUTH_TOKEN so an
// unconfigured deploy keeps working, but while it does, every holder of the
// shared bearer (the backend's MCP clients included) can mint an identity for
// any user id. Set PROXY_IDENTITY_SIGNING_KEY here and on the backend
// together — the backend reads the same variable.
const PROXY_IDENTITY_SIGNING_KEY = process.env.PROXY_IDENTITY_SIGNING_KEY || "";
const BACKEND_MEASUREMENT_HEADERS = [
  "x-neura-row-count",
  "x-neura-serialized-bytes",
  "x-neura-elapsed-ms",
  "x-neura-projection-mode",
  "x-neura-cursor-present",
];
// Hosted-document HTML carries a `sandbox` CSP (plus nosniff / no-referrer /
// noindex) from the backend. Forward them verbatim so the document runs in an
// opaque origin even when this URL is opened directly, not only inside the
// sandboxed /d/[token] iframe. Only forwarded when the backend sent them.
const FORWARDED_SECURITY_HEADERS = [
  "Content-Security-Policy",
  "X-Content-Type-Options",
  "Referrer-Policy",
  "X-Robots-Tag",
];
const PROXY_BACKEND_ROUTE_HEADER = "x-neura-proxy-backend-route";
// FastAPI routes that require a trailing slash emit a 307 redirect; add the
// slash proactively for known POST-only collection endpoints to avoid the
// round-trip. Extend this list if other routes exhibit the same pattern.
const TRAILING_SLASH_POSTS = new Set(["/api/projects"]);
const BACKEND_PROXY_PATHS = new Set([
  "entities",
  "meetings",
  "onboarding",
  "prs",
]);

/**
 * HMAC-sign the user ID so the backend can verify the proxy is the source.
 * Uses PROXY_IDENTITY_SIGNING_KEY (falling back to API_AUTH_TOKEN) as the
 * signing key — never exposed to the browser.
 */
function signUserId(userId: string): string {
  const key = PROXY_IDENTITY_SIGNING_KEY || API_AUTH_TOKEN || "no-auth-token";
  return crypto.createHmac("sha256", key).update(userId).digest("hex");
}

const STATIC_OAUTH_REDIRECT_ORIGINS = [
  "https://github.com",
  "https://slack.com",
  "https://api.neura.abhirupghosh.com",
];

function originFromUrl(value: string | undefined | null): string | null {
  if (!value) return null;
  try {
    return new URL(value).origin;
  } catch {
    return null;
  }
}

/** Origins a provider/API 302 may send the browser to. */
function oauthRedirectAllowedOrigins(req: NextRequest): string[] {
  const origins = new Set<string>(STATIC_OAUTH_REDIRECT_ORIGINS);
  for (const raw of [
    process.env.NEXT_PUBLIC_APP_URL,
    process.env.NEXTAUTH_URL,
    process.env.OAUTH_BACKEND_URL,
  ]) {
    const origin = originFromUrl(raw);
    if (origin) origins.add(origin);
  }
  const requestUrl = new URL(req.url);
  const forwardedHost =
    req.headers.get("x-forwarded-host") ||
    req.headers.get("host") ||
    requestUrl.host;
  const forwardedProto =
    req.headers.get("x-forwarded-proto") ||
    requestUrl.protocol.replace(":", "");
  const requestOrigin = originFromUrl(`${forwardedProto}://${forwardedHost}`);
  if (requestOrigin) origins.add(requestOrigin);
  return [...origins];
}

function classifyBackendRoute(baseUrl: string): "local" | "private" | "public" {
  try {
    const hostname = new URL(baseUrl).hostname;
    if (
      hostname === "localhost" ||
      hostname === "127.0.0.1" ||
      hostname === "::1"
    ) {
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
  proxyBackendRoute: string,
): Headers {
  const headers = new Headers({
    "Content-Type":
      backendRes.headers.get("content-type") || "application/json",
    [PROXY_BACKEND_ROUTE_HEADER]: proxyBackendRoute,
  });
  for (const name of BACKEND_MEASUREMENT_HEADERS) {
    const value = backendRes.headers.get(name);
    if (value) {
      headers.set(name, value);
    }
  }
  for (const name of FORWARDED_SECURITY_HEADERS) {
    const value = backendRes.headers.get(name);
    if (value) {
      headers.set(name, value);
    }
  }
  return headers;
}

/** GET /api/proxy/evidence/{id}/media — bytes, not JSON. */
function isEvidenceMediaPath(path: string[]): boolean {
  return (
    path.length === 3 &&
    path[0] === "evidence" &&
    path[2] === "media" &&
    Boolean(path[1])
  );
}

const MEDIA_SESSION_TTL_MS = 15_000;
const MEDIA_SESSION_CACHE_MAX = 256;

type CachedMediaSession = { session: AuthSession; expiresAt: number };
const mediaSessionCache = new Map<string, CachedMediaSession>();

function mediaSessionCacheKey(req: NextRequest): string {
  const header = req.headers.get("cookie");
  if (header) return `h:${header}`;
  const pairs = req.cookies
    .getAll()
    .map((cookie) => `${cookie.name}=${cookie.value}`)
    .sort();
  if (pairs.length > 0) return `c:${pairs.join(";")}`;
  const dumped: string[] = [];
  req.headers.forEach((value, key) => {
    dumped.push(`${key.toLowerCase()}=${value}`);
  });
  dumped.sort();
  return `d:${dumped.join("|")}`;
}

async function getSessionForProxy(
  req: NextRequest,
  path: string[],
): Promise<AuthSession | null> {
  if (!isEvidenceMediaPath(path)) {
    return getSession(req.headers);
  }
  const cacheKey = mediaSessionCacheKey(req);
  const now = Date.now();
  const hit = mediaSessionCache.get(cacheKey);
  if (hit && hit.expiresAt > now) {
    return hit.session;
  }
  const session = await getSession(req.headers);
  if (session) {
    if (mediaSessionCache.size >= MEDIA_SESSION_CACHE_MAX) {
      const oldest = mediaSessionCache.keys().next().value;
      if (oldest) mediaSessionCache.delete(oldest);
    }
    mediaSessionCache.set(cacheKey, {
      session,
      expiresAt: now + MEDIA_SESSION_TTL_MS,
    });
  }
  return session;
}

function isBinaryMediaContentType(contentType: string | null): boolean {
  const type = (contentType ?? "").split(";", 1)[0].trim().toLowerCase();
  return type.startsWith("video/") || type.startsWith("image/");
}

/**
 * Evidence media (and any video/image response) must be piped, not
 * ``text()``-decoded — UTF-8 would corrupt JPEG/MP4/WebM bytes.
 */
function shouldStreamBinaryBody(
  path: string[],
  contentType: string | null,
): boolean {
  return isEvidenceMediaPath(path) || isBinaryMediaContentType(contentType);
}

function buildMediaResponseHeaders(
  backendRes: Response,
  proxyBackendRoute: string,
): Headers {
  const headers = new Headers({
    [PROXY_BACKEND_ROUTE_HEADER]: proxyBackendRoute,
  });
  const contentType = backendRes.headers.get("content-type");
  if (contentType) {
    headers.set("Content-Type", contentType);
  }
  for (const name of [
    "Content-Length",
    "Content-Range",
    "Accept-Ranges",
    "Cache-Control",
    "Content-Disposition",
    "X-Content-Type-Options",
  ] as const) {
    const value = backendRes.headers.get(name);
    if (value) {
      headers.set(name, value);
    }
  }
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
  { params }: { params: Promise<{ path: string[] }> },
): Promise<NextResponse> {
  const { path } = await params;
  const deploymentPlane =
    path[0] === "projects" && path[2] === "deployment-plane";
  if (
    deploymentPlane &&
    (!PROXY_IDENTITY_SIGNING_KEY ||
      PROXY_IDENTITY_SIGNING_KEY === API_AUTH_TOKEN)
  ) {
    return NextResponse.json(
      { detail: "Dedicated proxy identity signing key required" },
      { status: 503 },
    );
  }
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
  const isLegacyOAuthProxy =
    path.length >= 3 &&
    ((path[0] === "linear" && path[1] === "oauth") ||
      (path[0] === "github" && path[1] === "oauth"));
  const isIdentityOAuthProxy =
    path[0] === "identities" &&
    (path[1] === "github" || path[1] === "slack") &&
    (path[2] === "begin" || path[2] === "launch" || path[2] === "callback");
  const isOAuthProxy = isLegacyOAuthProxy || isIdentityOAuthProxy;
  // Provider 302s must reach the browser. Follow-mode swallows them in Node.
  const isOAuthRedirectHop =
    isOAuthProxy &&
    (path[path.length - 1] === "callback" ||
      path[path.length - 1] === "begin" ||
      path[path.length - 1] === "launch");
  // Only provider→us callbacks are anonymous. begin needs a session.
  const isOAuthCallback = isOAuthProxy && path[path.length - 1] === "callback";
  const backendBaseUrl = isOAuthProxy ? OAUTH_BACKEND_URL : BACKEND_URL;
  const proxyBackendRoute = isOAuthProxy
    ? `oauth-${classifyBackendRoute(backendBaseUrl)}`
    : classifyBackendRoute(backendBaseUrl);
  const url = new URL(backendPath, backendBaseUrl);
  const requestUrl = new URL(req.url);
  const forwardedHost =
    req.headers.get("x-forwarded-host") ||
    req.headers.get("host") ||
    requestUrl.host;
  const forwardedProto =
    req.headers.get("x-forwarded-proto") ||
    requestUrl.protocol.replace(":", "");

  // Forward query string
  req.nextUrl.searchParams.forEach((value, key) => {
    url.searchParams.set(key, value);
  });

  const incomingContentType =
    req.headers.get("content-type") || "application/json";
  const isMultipart = incomingContentType
    .toLowerCase()
    .startsWith("multipart/");
  const headers: Record<string, string> = {
    "Content-Type": incomingContentType,
  };
  // Video players send Range; the backend honors it with 206. Only
  // forward on the evidence media path so JSON endpoints never see a
  // partial-content request.
  if (isEvidenceMediaPath(path)) {
    const range = req.headers.get("range");
    if (range) {
      headers["Range"] = range;
    }
  }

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

  // Authenticate BEFORE forwarding. The `Authorization: Bearer
  // ${API_AUTH_TOKEN}` header set above makes every forwarded request
  // trusted by the backend, so this check is the only thing standing between
  // an anonymous caller and the dashboard's data. Returning here also keeps
  // anonymous traffic off the shared token's rate-limit bucket.
  const session = await getSessionForProxy(req, path);
  if (!session && !isOAuthCallback) {
    return NextResponse.json(
      { error: "Unauthorized" },
      {
        status: 401,
        headers: { [PROXY_BACKEND_ROUTE_HEADER]: proxyBackendRoute },
      },
    );
  }

  // Forward authenticated user ID from Better Auth session with HMAC signature
  // so the backend can verify this header came from the trusted proxy.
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

  try {
    const backendRes = await fetch(url.toString(), {
      method: req.method,
      headers,
      body,
      cache: "no-store",
      redirect: isOAuthRedirectHop ? "manual" : "follow",
    });

    // Pass backend redirects through to the browser (OAuth hops).
    // Validate the Location origin to prevent open redirects.
    if (
      isOAuthRedirectHop &&
      backendRes.status >= 300 &&
      backendRes.status < 400
    ) {
      const location = backendRes.headers.get("location");
      const parsedOrigin = originFromUrl(location);
      const allowedOrigins = oauthRedirectAllowedOrigins(req);
      if (parsedOrigin && allowedOrigins.includes(parsedOrigin)) {
        return NextResponse.redirect(location!, backendRes.status);
      }
      // Origin not in allowlist — return an explicit error instead of
      // falling through to a broken 302 with no Location header.
      return NextResponse.json(
        { error: "Redirect origin not allowed" },
        { status: 403 },
      );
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

    const backendContentType = backendRes.headers.get("content-type");
    if (shouldStreamBinaryBody(path, backendContentType)) {
      return new NextResponse(backendRes.body, {
        status: backendRes.status,
        headers: buildMediaResponseHeaders(backendRes, proxyBackendRoute),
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
      {
        status: 502,
        headers: { [PROXY_BACKEND_ROUTE_HEADER]: proxyBackendRoute },
      },
    );
  }
}

export const GET = handler;
export const POST = handler;
export const PUT = handler;
export const DELETE = handler;
export const PATCH = handler;
