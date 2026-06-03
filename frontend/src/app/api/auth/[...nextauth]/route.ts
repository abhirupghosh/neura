/**
 * Reverse proxy for Better Auth.
 *
 * Forwards all /api/auth/* requests to the standalone Better Auth server.
 * This makes auth cookies first-party (set on the frontend domain) and
 * avoids cross-origin cookie issues with Safari ITP.
 */
import { NextRequest, NextResponse } from "next/server";

const AUTH_SERVER_URL =
  process.env.AUTH_SERVER_URL ||
  (process.env.BETTER_AUTH_URL
    ? `https://${process.env.BETTER_AUTH_URL}`
    : null) ||
  "http://localhost:4000";

async function handler(req: NextRequest): Promise<NextResponse> {
  const url = new URL(req.url);
  const targetUrl = `${AUTH_SERVER_URL}${url.pathname}${url.search}`;
  const forwardedHost = req.headers.get("x-forwarded-host") || req.headers.get("host") || url.host;
  const forwardedProto =
    req.headers.get("x-forwarded-proto") || url.protocol.replace(":", "");
  const forwardedOrigin = `${forwardedProto}://${forwardedHost}`;

  const headers = new Headers();
  // Forward essential headers
  for (const key of ["content-type", "cookie", "authorization", "user-agent"]) {
    const val = req.headers.get(key);
    if (val) headers.set(key, val);
  }
  // Tell the auth server the real origin so it can set cookies correctly
  headers.set("x-forwarded-host", forwardedHost);
  headers.set("x-forwarded-proto", forwardedProto);
  headers.set("origin", forwardedOrigin);

  let body: string | null = null;
  if (req.method !== "GET" && req.method !== "HEAD") {
    body = await req.text();
  }

  try {
	    const upstream = await fetch(targetUrl, {
	      method: req.method,
	      headers,
	      body,
	      cache: "no-store",
	      redirect: "manual",
	    });

    // Build the response, forwarding status + body
    const resHeaders = new Headers();
    upstream.headers.forEach((value, key) => {
      // Forward all headers except hop-by-hop ones
      const lower = key.toLowerCase();
      if (lower === "transfer-encoding" || lower === "connection") return;
      resHeaders.append(key, value);
    });

    const resBody = upstream.body;
    return new NextResponse(resBody, {
      status: upstream.status,
      headers: resHeaders,
    });
  } catch (err) {
    console.error("[auth-proxy] Failed to reach auth server:", err);
    return NextResponse.json(
      { error: "Auth server unavailable" },
      { status: 502 }
    );
  }
}

export const GET = handler;
export const POST = handler;
