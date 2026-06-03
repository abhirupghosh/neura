/**
 * Server-side proxy for the prototype-shotgun static asset mount.
 *
 * The backend (FastAPI on the api host) serves variant PNGs at
 * `/static/prototypes/<run_id>/v<index>.png` via a ``StaticFiles`` mount.
 * The storage backend returns those paths verbatim as
 * ``Prototype.image_url`` — they're host-relative on purpose so the same
 * URL works from server-rendered HTML and from the browser.
 *
 * But when the frontend lives on a different origin (e.g.
 * https://neura.abhirupghosh.com vs. https://api.neura.abhirupghosh.com in prod),
 * the browser resolves `/static/...` against the frontend host and hits
 * a 404. Rather than ship absolute URLs (which would require a new
 * settings field + Infisical edit + risk leaking the api hostname into
 * the DB), we proxy the static path through this Next.js route — same
 * pattern as `/api/proxy/[...path]/route.ts` for the JSON API.
 *
 * The proxy:
 *  - is GET-only (PNG fetch, no writes),
 *  - streams the body (PNGs are up to ~1MB — no need to buffer),
 *  - forwards the API_AUTH_TOKEN bearer in case the static mount is
 *    ever moved behind auth (today it's public; future-proofing),
 *  - preserves cache headers from upstream so the browser can cache
 *    variant PNGs aggressively.
 */
import { NextRequest, NextResponse } from "next/server";

const BACKEND_URL = process.env.BACKEND_URL || "http://127.0.0.1:7892";
const API_AUTH_TOKEN = process.env.API_AUTH_TOKEN || "";

const CACHEABLE_RESPONSE_HEADERS = new Set([
  "content-type",
  "content-length",
  "etag",
  "last-modified",
  "cache-control",
  "accept-ranges",
]);

async function handler(
  req: NextRequest,
  { params }: { params: Promise<{ path: string[] }> },
): Promise<NextResponse> {
  const { path } = await params;
  // Reconstruct the upstream path: `/static/prototypes/<...path>`.
  const safeSegments = path.filter((segment) => segment && segment !== "..");
  const backendPath = `/static/prototypes/${safeSegments.join("/")}`;
  const url = new URL(backendPath, BACKEND_URL);

  // Forward query string (e.g. cache-busting `?v=`).
  req.nextUrl.searchParams.forEach((value, key) => {
    url.searchParams.set(key, value);
  });

  const upstreamHeaders: Record<string, string> = {};
  if (API_AUTH_TOKEN) {
    upstreamHeaders["Authorization"] = `Bearer ${API_AUTH_TOKEN}`;
  }
  // Preserve If-None-Match / If-Modified-Since for 304 responses.
  const inm = req.headers.get("if-none-match");
  if (inm) upstreamHeaders["If-None-Match"] = inm;
  const ims = req.headers.get("if-modified-since");
  if (ims) upstreamHeaders["If-Modified-Since"] = ims;

  try {
	    const backendRes = await fetch(url.toString(), {
	      method: "GET",
	      headers: upstreamHeaders,
	      cache: "no-store",
	      redirect: "follow",
	    });

    const responseHeaders = new Headers();
    backendRes.headers.forEach((value, key) => {
      if (CACHEABLE_RESPONSE_HEADERS.has(key.toLowerCase())) {
        responseHeaders.set(key, value);
      }
    });
    // If the backend didn't emit a Cache-Control, default to a short
    // public cache so the same variant doesn't roundtrip every render
    // during a feedback session.
    if (!responseHeaders.has("Cache-Control") && backendRes.ok) {
      responseHeaders.set("Cache-Control", "public, max-age=300");
    }

    if (backendRes.status === 304 || backendRes.status === 204) {
      return new NextResponse(null, {
        status: backendRes.status,
        headers: responseHeaders,
      });
    }

    return new NextResponse(backendRes.body, {
      status: backendRes.status,
      headers: responseHeaders,
    });
  } catch (err) {
    console.error("[static-prototypes-proxy] backend request failed:", err);
    return NextResponse.json(
      { error: "Backend unavailable" },
      { status: 502 },
    );
  }
}

export const GET = handler;
export const HEAD = handler;
