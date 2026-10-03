import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const getSession = vi.fn();
vi.mock("@/lib/auth/server", () => ({
  getSession: (...args: unknown[]) => getSession(...args),
}));

/** A minimal Better Auth session, enough for the proxy's gate + headers. */
const SESSION = {
  session: { id: "s1", token: "t1", userId: "u1", expiresAt: "2099-01-01T00:00:00Z" },
  user: { id: "u1", name: "Ada", email: "ada@example.com" },
};

const ORIGINAL_ENV = { ...process.env };

beforeEach(() => {
  vi.resetModules();
  // Signed in by default — the anonymous cases opt out explicitly so a
  // future test can never lose its auth gate by forgetting to set one up.
  getSession.mockReset();
  getSession.mockResolvedValue(SESSION);
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 })),
  );
  process.env = {
    ...ORIGINAL_ENV,
    BACKEND_URL: "http://neura-api.railway.internal:8080",
    OAUTH_BACKEND_URL: "https://api.neura.abhirupghosh.com",
    NEXT_PUBLIC_APP_URL: "https://neura.abhirupghosh.com",
  };
});

afterEach(() => {
  vi.unstubAllGlobals();
  process.env = { ...ORIGINAL_ENV };
});

async function loadRoute() {
  return import("./route");
}

function request(path: string, init?: { headers?: Record<string, string> }) {
  return new NextRequest(`https://neura.abhirupghosh.com${path}`, {
    headers: {
      host: "neura.abhirupghosh.com",
      ...init?.headers,
    },
  });
}

function lastFetchCall() {
  const fetchMock = vi.mocked(globalThis.fetch);
  const [url, init] = fetchMock.mock.calls.at(-1) ?? [];
  return { url: String(url), init };
}

describe("frontend proxy document security headers", () => {
  // Exactly what neura.documents.render.sandbox_headers() sends for an internal
  // (project) document served in-app.
  const SANDBOX_CSP =
    "sandbox allow-scripts allow-popups allow-forms allow-modals allow-downloads; " +
    "frame-ancestors 'self'";
  const CONTENT_PATH = ["documents", "by-token", "tok", "content"];

  function stubDocumentBackend() {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response("<script>fetch('/api/proxy/me')</script>", {
            status: 200,
            headers: {
              "content-type": "text/html; charset=utf-8",
              "content-security-policy": SANDBOX_CSP,
              "x-content-type-options": "nosniff",
              "referrer-policy": "no-referrer",
              "x-robots-tag": "noindex, nofollow",
            },
          }),
      ),
    );
  }

  it("forwards the backend's document security headers verbatim", async () => {
    stubDocumentBackend();
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/documents/by-token/tok/content"), {
      params: Promise.resolve({ path: CONTENT_PATH }),
    });

    expect(response.headers.get("content-security-policy")).toBe(SANDBOX_CSP);
    expect(response.headers.get("x-content-type-options")).toBe("nosniff");
    expect(response.headers.get("referrer-policy")).toBe("no-referrer");
    expect(response.headers.get("x-robots-tag")).toBe("noindex, nofollow");
    expect(response.headers.get("content-type")).toBe("text/html; charset=utf-8");
  });

  it("keeps the sandbox on a direct top-level navigation, not only inside the iframe", async () => {
    stubDocumentBackend();
    const route = await loadRoute();

    // A link opened in a new tab: no iframe, so the sandbox attribute on
    // /d/[token] does not apply and the CSP is the only isolation left.
    const response = await route.GET(
      request("/api/proxy/documents/by-token/tok/content", {
        headers: {
          "sec-fetch-dest": "document",
          "sec-fetch-mode": "navigate",
          "sec-fetch-site": "none",
        },
      }),
      { params: Promise.resolve({ path: CONTENT_PATH }) },
    );

    const csp = response.headers.get("content-security-policy") ?? "";
    expect(csp).toMatch(/^sandbox /);
    // allow-same-origin would give the document the dashboard's origin (and
    // with it the session); its absence is what makes the origin opaque.
    expect(csp).not.toContain("allow-same-origin");
  });

  it("never synthesizes security headers the backend did not send", async () => {
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/projects"), {
      params: Promise.resolve({ path: ["projects"] }),
    });

    expect(response.headers.get("content-security-policy")).toBeNull();
    expect(response.headers.get("referrer-policy")).toBeNull();
    expect(response.headers.get("x-robots-tag")).toBeNull();
    expect(response.headers.get("x-content-type-options")).toBeNull();
  });
});

describe("frontend proxy backend routing", () => {
  it("routes ordinary API traffic through BACKEND_URL for Railway private networking", async () => {
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/telemetry/sessions?view=summary&limit=50"), {
      params: Promise.resolve({ path: ["telemetry", "sessions"] }),
    });

    const { url, init } = lastFetchCall();
    expect(url).toBe(
      "http://neura-api.railway.internal:8080/api/telemetry/sessions?view=summary&limit=50",
    );
    expect(init?.redirect).toBe("follow");
    expect(init?.cache).toBe("no-store");
    expect(response.headers.get("x-neura-proxy-backend-route")).toBe("private");
  });

  it("labels ordinary API traffic as public when BACKEND_URL is public", async () => {
    process.env.BACKEND_URL = "https://api.neura.abhirupghosh.com";
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/telemetry/sessions?view=summary"), {
      params: Promise.resolve({ path: ["telemetry", "sessions"] }),
    });

    const { url } = lastFetchCall();
    expect(url).toBe("https://api.neura.abhirupghosh.com/api/telemetry/sessions?view=summary");
    expect(response.headers.get("x-neura-proxy-backend-route")).toBe("public");
  });

  it("keeps GitHub OAuth callbacks on OAUTH_BACKEND_URL and preserves browser redirects", async () => {
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/github/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["github", "oauth", "callback"] }),
    });

    const { url, init } = lastFetchCall();
    expect(url).toBe("https://api.neura.abhirupghosh.com/api/github/oauth/callback?code=abc");
    expect(init?.redirect).toBe("manual");
    expect(response.headers.get("x-neura-proxy-backend-route")).toBe("oauth-public");
  });

  it("does not follow identity begin 302s so GitHub/Slack see the browser", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(null, {
            status: 302,
            headers: {
              location: "https://api.neura.abhirupghosh.com/api/identities/github/launch?state=abc",
            },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/identities/github/begin"), {
      params: Promise.resolve({ path: ["identities", "github", "begin"] }),
    });

    const { url, init } = lastFetchCall();
    expect(url).toBe("https://api.neura.abhirupghosh.com/api/identities/github/begin");
    expect(init?.redirect).toBe("manual");
    expect(response.status).toBe(302);
    expect(response.headers.get("location")).toBe(
      "https://api.neura.abhirupghosh.com/api/identities/github/launch?state=abc",
    );
  });

  it("allows identity begin 302s when NEXT_PUBLIC_APP_URL is unset", async () => {
    delete process.env.NEXT_PUBLIC_APP_URL;
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(null, {
            status: 302,
            headers: {
              location: "https://api.neura.abhirupghosh.com/api/identities/github/launch?state=abc",
            },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/identities/github/begin"), {
      params: Promise.resolve({ path: ["identities", "github", "begin"] }),
    });

    expect(response.status).toBe(302);
    expect(response.headers.get("location")).toBe(
      "https://api.neura.abhirupghosh.com/api/identities/github/launch?state=abc",
    );
  });

  it("allows identity callback hops to the request host without NEXT_PUBLIC_APP_URL", async () => {
    delete process.env.NEXT_PUBLIC_APP_URL;
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(null, {
            status: 302,
            headers: {
              location: "https://neura.abhirupghosh.com/settings#identity_pending=tok",
            },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(
      request("/api/proxy/identities/slack/callback?code=abc&state=st"),
      { params: Promise.resolve({ path: ["identities", "slack", "callback"] }) },
    );

    expect(response.status).toBe(302);
    expect(response.headers.get("location")).toBe(
      "https://neura.abhirupghosh.com/settings#identity_pending=tok",
    );
  });

  it("keeps Linear OAuth callbacks on OAUTH_BACKEND_URL and preserves browser redirects", async () => {
    const route = await loadRoute();

    await route.GET(request("/api/proxy/linear/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["linear", "oauth", "callback"] }),
    });

    const { url, init } = lastFetchCall();
    expect(url).toBe("https://api.neura.abhirupghosh.com/api/linear/oauth/callback?code=abc");
    expect(init?.redirect).toBe("manual");
  });

  it("passes allowed OAuth callback redirects through to the browser", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(null, {
            status: 302,
            headers: {
              location: "https://neura.abhirupghosh.com/settings/github/installations",
            },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/github/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["github", "oauth", "callback"] }),
    });

    expect(response.status).toBe(302);
    expect(response.headers.get("location")).toBe(
      "https://neura.abhirupghosh.com/settings/github/installations",
    );
    const { init } = lastFetchCall();
    expect(init?.redirect).toBe("manual");
  });

  it("preserves non-302 allowed OAuth callback redirect statuses", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(null, {
            status: 307,
            headers: {
              location: "https://neura.abhirupghosh.com/settings/linear",
            },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/linear/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["linear", "oauth", "callback"] }),
    });

    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe("https://neura.abhirupghosh.com/settings/linear");
  });

  it("blocks OAuth callback redirects to unexpected origins", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(null, {
            status: 302,
            headers: {
              location: "https://evil.example/phish",
            },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/github/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["github", "oauth", "callback"] }),
    });

    expect(response.status).toBe(403);
    expect(await response.json()).toEqual({ error: "Redirect origin not allowed" });
  });

  it("blocks OAuth callback redirects with invalid locations", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(null, {
            status: 302,
            headers: {
              location: "not a url",
            },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/linear/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["linear", "oauth", "callback"] }),
    });

    expect(response.status).toBe(403);
    expect(await response.json()).toEqual({ error: "Redirect origin not allowed" });
  });
});

describe("frontend proxy authentication gate", () => {
  it("rejects an unauthenticated API read without contacting the backend", async () => {
    // The proxy holds API_AUTH_TOKEN, so a forwarded request is already
    // trusted by the backend. Without this gate, `curl /api/proxy/...`
    // reads the dashboard's data with no cookie at all.
    getSession.mockResolvedValue(null);
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/website-inquiries?limit=200"), {
      params: Promise.resolve({ path: ["website-inquiries"] }),
    });

    expect(response.status).toBe(401);
    expect(await response.json()).toEqual({ error: "Unauthorized" });
    expect(vi.mocked(globalThis.fetch)).not.toHaveBeenCalled();
  });

  it("never forwards the shared API token on an unauthenticated request", async () => {
    getSession.mockResolvedValue(null);
    process.env.API_AUTH_TOKEN = "super-secret";
    const route = await loadRoute();

    await route.GET(request("/api/proxy/telemetry/sessions"), {
      params: Promise.resolve({ path: ["telemetry", "sessions"] }),
    });

    expect(vi.mocked(globalThis.fetch)).not.toHaveBeenCalled();
  });

  it("rejects unauthenticated writes too", async () => {
    getSession.mockResolvedValue(null);
    const route = await loadRoute();

    const response = await route.POST(request("/api/proxy/projects"), {
      params: Promise.resolve({ path: ["projects"] }),
    });

    expect(response.status).toBe(401);
    expect(vi.mocked(globalThis.fetch)).not.toHaveBeenCalled();
  });

  it("forwards an authenticated read and signs the user id", async () => {
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/website-inquiries?limit=50"), {
      params: Promise.resolve({ path: ["website-inquiries"] }),
    });

    expect(response.status).toBe(200);
    const { init } = lastFetchCall();
    const headers = init?.headers as Record<string, string>;
    expect(headers["X-User-Id"]).toBe("u1");
    expect(headers["X-User-Id-Signature"]).toBeTruthy();
  });

  it("still allows anonymous OAuth callbacks — they are provider redirects", async () => {
    // Documented exception: gating these would silently break account
    // linking if the session cookie's SameSite policy ever changed, and the
    // callback returns a redirect, not data.
    getSession.mockResolvedValue(null);
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/github/oauth/callback?code=abc"), {
      params: Promise.resolve({ path: ["github", "oauth", "callback"] }),
    });

    expect(response.status).toBe(200);
    expect(vi.mocked(globalThis.fetch)).toHaveBeenCalled();
  });

  it("does not extend the anonymous exception to non-callback oauth paths", async () => {
    getSession.mockResolvedValue(null);
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/linear/oauth/authorize"), {
      params: Promise.resolve({ path: ["linear", "oauth", "authorize"] }),
    });

    expect(response.status).toBe(401);
    expect(vi.mocked(globalThis.fetch)).not.toHaveBeenCalled();
  });

  it("requires a session for identity OAuth begin", async () => {
    getSession.mockResolvedValue(null);
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/identities/github/begin"), {
      params: Promise.resolve({ path: ["identities", "github", "begin"] }),
    });

    expect(response.status).toBe(401);
    expect(vi.mocked(globalThis.fetch)).not.toHaveBeenCalled();
  });

  it("allows anonymous identity callbacks — they are provider redirects", async () => {
    getSession.mockResolvedValue(null);
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(null, {
            status: 302,
            headers: {
              location: "https://neura.abhirupghosh.com/settings#identity_pending=tok",
            },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(
      request("/api/proxy/identities/slack/callback?code=abc&state=st"),
      { params: Promise.resolve({ path: ["identities", "slack", "callback"] }) },
    );

    expect(response.status).toBe(302);
    expect(vi.mocked(globalThis.fetch)).toHaveBeenCalled();
    expect(response.headers.get("location")).toBe(
      "https://neura.abhirupghosh.com/settings#identity_pending=tok",
    );
  });

  it("passes identity callback redirects to the settings confirm page", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(null, {
            status: 302,
            headers: {
              location: "https://neura.abhirupghosh.com/settings#identity_pending=tok",
            },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(
      request("/api/proxy/identities/github/callback?code=abc&state=st"),
      { params: Promise.resolve({ path: ["identities", "github", "callback"] }) },
    );

    expect(response.status).toBe(302);
    expect(response.headers.get("location")).toBe(
      "https://neura.abhirupghosh.com/settings#identity_pending=tok",
    );
  });
});

describe("frontend proxy evidence media streaming", () => {
  const EVIDENCE_ID = "11111111-1111-1111-1111-111111111111";
  const MEDIA_PATH = `/api/proxy/evidence/${EVIDENCE_ID}/media`;
  const MEDIA_SEGMENTS = ["evidence", EVIDENCE_ID, "media"] as string[];
  // Bytes that are not valid UTF-8 — text() would replace them with U+FFFD.
  const BINARY = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10]);

  function stubBinary(init?: { status?: number; contentType?: string; extra?: HeadersInit }) {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(BINARY, {
            status: init?.status ?? 206,
            headers: {
              "content-type": init?.contentType ?? "video/mp4",
              "content-length": String(BINARY.byteLength),
              "content-range": `bytes 0-5/64`,
              "accept-ranges": "bytes",
              "cache-control": "private, max-age=3600",
              "x-content-type-options": "nosniff",
              "content-disposition": 'inline; filename="clip.mp4"',
              ...init?.extra,
            },
          }),
      ),
    );
  }

  it("forwards Range and pipes evidence media without UTF-8 decoding", async () => {
    stubBinary();
    const route = await loadRoute();

    const response = await route.GET(
      request(MEDIA_PATH, { headers: { Range: "bytes=0-5" } }),
      { params: Promise.resolve({ path: MEDIA_SEGMENTS }) },
    );

    const { url, init } = lastFetchCall();
    expect(url).toBe(
      `http://neura-api.railway.internal:8080/api/evidence/${EVIDENCE_ID}/media`,
    );
    const headers = init?.headers as Record<string, string>;
    expect(headers.Range).toBe("bytes=0-5");

    expect(response.status).toBe(206);
    expect(response.headers.get("content-type")).toBe("video/mp4");
    expect(response.headers.get("content-length")).toBe(String(BINARY.byteLength));
    expect(response.headers.get("content-range")).toBe("bytes 0-5/64");
    expect(response.headers.get("accept-ranges")).toBe("bytes");
    expect(response.headers.get("cache-control")).toBe("private, max-age=3600");
    expect(response.headers.get("x-content-type-options")).toBe("nosniff");
    expect(response.headers.get("content-disposition")).toBe('inline; filename="clip.mp4"');
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(BINARY);
  });

  it("caches getSession across a burst of evidence Range GETs", async () => {
    stubBinary();
    const route = await loadRoute();
    const headers = {
      cookie: "better-auth.session_token=abc",
      Range: "bytes=0-5",
    };
    for (let i = 0; i < 20; i += 1) {
      const response = await route.GET(request(MEDIA_PATH, { headers }), {
        params: Promise.resolve({ path: MEDIA_SEGMENTS }),
      });
      expect(response.status).toBe(206);
    }
    expect(getSession).toHaveBeenCalledTimes(1);
  });

  it("does not cache getSession for ordinary JSON API traffic", async () => {
    const route = await loadRoute();
    const headers = { cookie: "better-auth.session_token=abc" };
    await route.GET(request("/api/proxy/telemetry/sessions", { headers }), {
      params: Promise.resolve({ path: ["telemetry", "sessions"] }),
    });
    await route.GET(request("/api/proxy/telemetry/sessions", { headers }), {
      params: Promise.resolve({ path: ["telemetry", "sessions"] }),
    });
    expect(getSession).toHaveBeenCalledTimes(2);
  });

  it("streams image/* bodies even when the path is not /evidence/.../media", async () => {
    stubBinary({ status: 200, contentType: "image/jpeg" });
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/files/shot.jpg"), {
      params: Promise.resolve({ path: ["files", "shot.jpg"] }),
    });

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("image/jpeg");
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(BINARY);
    const headers = lastFetchCall().init?.headers as Record<string, string>;
    expect(headers.Range).toBeUndefined();
  });

  it("still decodes JSON as text", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(JSON.stringify({ id: EVIDENCE_ID, kind: "video" }), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(request(`/api/proxy/evidence/${EVIDENCE_ID}`), {
      params: Promise.resolve({ path: ["evidence", EVIDENCE_ID] }),
    });

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ id: EVIDENCE_ID, kind: "video" });
  });

  it("still pipes SSE as text/event-stream", async () => {
    const payload = "data: hello\n\n";
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(payload, {
            status: 200,
            headers: { "content-type": "text/event-stream" },
          }),
      ),
    );
    const route = await loadRoute();

    const response = await route.GET(request("/api/proxy/chats/abc/stream"), {
      params: Promise.resolve({ path: ["chats", "abc", "stream"] }),
    });

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/event-stream");
    expect(await response.text()).toBe(payload);
  });
});
